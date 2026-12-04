"""
codport FX package reader.

An FX package is what the T5 dumper writes for one `FxEffectDef`:

    fxpkg/<flattened asset name>/
        effect.json        the top-level effect, plus one entry per element
        elems.bin          the FxElemDef array, verbatim
        vel_samples.bin    FxElemVelStateSample runs, shared by all elements
        vis_samples.bin    FxElemVisStateSample runs
        trail_verts.bin    FxTrailVertex runs
        trail_inds.bin     uint16 index runs

The element array is stored verbatim because `FxElemDef` is byte-identical in
T5 and T6 -- 292 bytes, all 45 fields at the same offsets, the same
`FxElemType` ordinals. The C++ dumper asserts this at compile time. Everything
an emitter does (spawn rate, lifetime, velocity ranges, colour and size curves,
atlas layout, collision box) therefore crosses unchanged, and this module never
needs to parse it.

What this module *does* read is the manifest, because that holds the part bytes
cannot carry: the names of the materials, models, child effects and sound
aliases the elements point at. Those are what decide whether an effect can be
rebuilt in a Black Ops II zone, and what has to be shipped alongside it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Package layout version written by the dumpers. Mirrors `FX_PACKAGE_VERSION`.
PACKAGE_VERSION = 1

#: Directory name the dumpers group packages under, inside an OAT dump root.
PACKAGE_ROOT = "fxpkg"

#: Size of one FxElemDef. The same in T5 and T6; a package that disagrees was
#: written by a tool with a different idea of the struct and is not loadable.
ELEM_DEF_STRIDE = 292

#: Element kinds whose visual is a material.
MATERIAL_ELEMENTS: frozenset[str] = frozenset(
    {
        "sprite_billboard",
        "sprite_oriented",
        "sprite_rotated",
        "tail",
        "line",
        "trail",
        "cloud",
    }
)


class FxPackageError(Exception):
    """A package exists but is not self-consistent."""


def _strip_reference_marker(name: str) -> str:
    """
    Remove the leading comma that marks a reference.

    An asset the *source* zone only referenced is named ",foo" there and the
    dumper preserves that verbatim. The marker describes how the source zone
    obtained the asset and says nothing about the target, so it is dropped.
    """
    return name[1:] if name.startswith(",") else name


@dataclass(slots=True)
class FxElementInfo:
    """The re-linkable part of one emitter."""

    index: int = 0
    type: str = "unknown"
    visual_count: int = 0
    materials: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    """
    Every model this element may draw, not just the first.

    An element with `visualCount > 1` carries several visuals and Black Ops II
    picks among them per particle, so recording only `names[0]` silently hid
    the rest. That mattered: `env/debris/fx_debris_papers` draws
    `fx_decal_burnt_paper`, `..._paper2` and `..._paper3`, the first converted
    and the other two did not, and because only the first was reported the
    dependency check passed while the effect shipped two names resolving to
    null XModels -- an access violation during culling.
    """
    sound_alias: str = ""
    child_effect: str = ""
    """Set for a runner element, which spawns another effect."""
    effect_refs: list[str] = field(default_factory=list)
    """effectOnImpact / OnDeath / Emitted / Attached."""
    spawn_sound: str = ""

    @property
    def draws_without_material(self) -> bool:
        """
        A drawn element that names no material renders nothing.

        `visual_count == 0` is legitimate and occurs in stock content, so it is
        not counted here -- only an element that claims visuals and has none.
        """
        return (
            self.type in MATERIAL_ELEMENTS
            and self.visual_count > 0
            and not any(self.materials)
        )


@dataclass(slots=True)
class FxPackage:
    """One dumped effect."""

    name: str
    directory: Path
    source_game: str = ""
    source_zone: str = ""
    elem_count: int = 0
    looping_count: int = 0
    one_shot_count: int = 0
    emission_count: int = 0
    msec_looping_life: int = 0
    elements: list[FxElementInfo] = field(default_factory=list)

    # -- what shipping this effect requires --------------------------------

    def materials(self) -> list[str]:
        out: list[str] = []
        for element in self.elements:
            for name in element.materials:
                if name and name not in out:
                    out.append(name)
        return out

    def models(self) -> list[str]:
        out: list[str] = []
        for element in self.elements:
            for name in element.models:
                if name and name not in out:
                    out.append(name)
        return out

    def sounds(self) -> list[str]:
        out: list[str] = []
        for element in self.elements:
            for name in (element.sound_alias, element.spawn_sound):
                if name and name not in out:
                    out.append(name)
        return out

    def child_effects(self) -> list[str]:
        """Effects this one spawns. Each is a real dependency."""
        out: list[str] = []
        for element in self.elements:
            for name in [element.child_effect, *element.effect_refs]:
                if name and name not in out:
                    out.append(name)
        return out

    @property
    def is_looping(self) -> bool:
        return self.looping_count > 0

    def files(self) -> list[Path]:
        """Every file that must be copied for the linker to rebuild this."""
        return [p for p in sorted(self.directory.iterdir()) if p.is_file()]

    # -- reading -----------------------------------------------------------

    @classmethod
    def read(cls, directory: Path) -> "FxPackage":
        directory = Path(directory)
        manifest_path = directory / "effect.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FxPackageError(f"{manifest_path}: {exc}") from exc

        version = manifest.get("codportFxPackage")
        if version != PACKAGE_VERSION:
            raise FxPackageError(
                f"{manifest_path}: package version {version}, expected {PACKAGE_VERSION}"
            )

        elems = manifest.get("elems") or {}
        elem_count = int(elems.get("count") or 0)
        stride = int(elems.get("stride") or 0)
        if elem_count and stride != ELEM_DEF_STRIDE:
            raise FxPackageError(
                f"{manifest_path}: element stride {stride}, expected {ELEM_DEF_STRIDE}"
            )

        # The blob must be exactly as long as the manifest claims. A short one
        # would be read past the end by the linker.
        if elem_count:
            blob = directory / str(elems.get("file") or "elems.bin")
            expected = elem_count * ELEM_DEF_STRIDE
            actual = blob.stat().st_size if blob.is_file() else 0
            if actual != expected:
                raise FxPackageError(
                    f"{blob}: element blob is {actual} bytes, expected {expected}"
                )

        package = cls(
            name=str(manifest.get("name") or ""),
            directory=directory,
            source_game=str(manifest.get("sourceGame") or ""),
            source_zone=str(manifest.get("sourceZone") or ""),
            elem_count=elem_count,
            looping_count=int(manifest.get("elemDefCountLooping") or 0),
            one_shot_count=int(manifest.get("elemDefCountOneShot") or 0),
            emission_count=int(manifest.get("elemDefCountEmission") or 0),
            msec_looping_life=int(manifest.get("msecLoopingLife") or 0),
        )

        for entry in manifest.get("elements") or []:
            package.elements.append(_read_element(entry))
        return package


def _read_element(entry: dict[str, Any]) -> FxElementInfo:
    visuals = entry.get("visuals") or {}
    kind = str(visuals.get("kind") or "none")
    names = [_strip_reference_marker(str(n)) for n in (visuals.get("names") or []) if n]

    info = FxElementInfo(
        index=int(entry.get("index") or 0),
        type=str(entry.get("elemTypeName") or "unknown"),
        visual_count=int(entry.get("visualCount") or 0),
    )

    if kind == "material":
        info.materials = names
    elif kind == "mark":
        # A decal element carries two materials per visual.
        for pair in visuals.get("marks") or []:
            info.materials += [
                _strip_reference_marker(str(n)) for n in pair if n
            ]
    elif kind == "model":
        info.models = list(names)
    elif kind == "sound":
        info.sound_alias = names[0] if names else ""
    elif kind == "effect":
        info.child_effect = names[0] if names else ""

    info.effect_refs = [
        _strip_reference_marker(str(entry.get(key) or ""))
        for key in ("effectOnImpact", "effectOnDeath", "effectEmitted", "effectAttached")
        if entry.get(key)
    ]
    info.spawn_sound = _strip_reference_marker(str(entry.get("spawnSound") or ""))
    return info


def discover(dump_root: Path) -> dict[str, FxPackage]:
    """
    Read every FX package under an OAT dump root, keyed by effect name.

    A package that cannot be read is skipped rather than aborting the scan: one
    malformed effect should not cost the map the other hundred.
    """
    root = Path(dump_root) / PACKAGE_ROOT
    if not root.is_dir():
        return {}

    packages: dict[str, FxPackage] = {}
    for directory in sorted(root.iterdir()):
        if not (directory / "effect.json").is_file():
            continue
        try:
            package = FxPackage.read(directory)
        except FxPackageError:
            continue
        if package.name:
            packages[package.name] = package
    return packages


#: FxElemVisStateSample: a base and an amplitude FxElemVisualState, each colour (4 bytes, alpha last),
#: rotation delta and total, size[2] and scale -- 24 bytes each.
VIS_STATE_BYTES = 24
VIS_SAMPLE_BYTES = 2 * VIS_STATE_BYTES


def neutralize_distortion_colours(package_dir: Path, materials_dir: Path) -> int:
    """
    Give every element drawn with a distortion material a neutral grey colour (alpha kept).

    Black Ops II's distortion pixel shader (pimp_shader_distortion, techset distortion_81587199)
    writes `scene * vertexColour * 2`: a distortion sprite must be mid-grey to leave the scene's
    colour alone. Black Ops' ignored the colour, and its effects give distortion elements the
    effect's own tint -- zombie_coast v83: Mustang & Sally's flash (fx_tmp_m203_flash) drew dark red
    squares of the displaced scene. Returns how many samples were changed.
    """
    manifest_path = package_dir / "effect.json"
    vis_path = package_dir / "vis_samples.bin"
    if not manifest_path.is_file() or not vis_path.is_file():
        return 0
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    data = bytearray(vis_path.read_bytes())
    changed = 0
    for element in manifest.get("elements", []):
        names = (element.get("visuals") or {}).get("names") or []
        if not any(_is_distortion(_strip_reference_marker(str(n)), materials_dir) for n in names if n):
            continue
        samples = element.get("visSamples") or {}
        offset = int(samples.get("offset") or 0)
        count = int(samples.get("count") or 0)
        for i in range(count):
            at = offset + i * VIS_SAMPLE_BYTES
            if at + VIS_SAMPLE_BYTES > len(data):
                break
            data[at:at + 3] = b"\x80\x80\x80"                                  # base colour: grey
            data[at + VIS_STATE_BYTES:at + VIS_STATE_BYTES + 3] = b"\x00\x00\x00"  # no colour variance
            changed += 1
    if changed:
        vis_path.write_bytes(bytes(data))
    return changed


def _is_distortion(material: str, materials_dir: Path) -> bool:
    path = materials_dir / f"{material}.json"
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("techniqueSet", "")).startswith("distortion")
    except (OSError, ValueError):
        return "distortion" in material.lower()


#: Black Ops' element flag bits the linker turns into Black Ops II's USE_COLLISION (0x200) and
#: DIE_ON_TOUCH (0x400) (FxLoaderT6 T5_ELEM_FLAG_BITS: bits 8 and 9 move up one).
T5_COLLISION_BITS = 0x100 | 0x200


def clear_cloud_collision(package_dir: Path) -> int:
    """
    Clear collision and die-on-touch on the effect's particle-cloud elements; how many were changed.

    zombie_coast's falling snow is cloud elements only (fx_zombie_coast_snow_med, _snow_oneshot, the
    blizzard's fx_zmb_coast_blizzard_med) and never drew on Black Ops II (v102, blizzard in view: no
    flakes), while its sprite snow did. Its clouds carry the two collision bits, which on Black Ops II
    kill a cloud the moment it touches the world -- the player's snow spawns at their feet; Black Ops
    II's own snow clouds (mp_frostbite's flurries) carry neither.
    """
    manifest_path = Path(package_dir) / "effect.json"
    elems_path = Path(package_dir) / "elems.bin"
    if not manifest_path.is_file() or not elems_path.is_file():
        return 0
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if str(manifest.get("sourceGame", "")).upper() != "T5":
        return 0
    data = bytearray(elems_path.read_bytes())
    changed = 0
    for element in manifest.get("elements", []):
        if element.get("elemTypeName") != "cloud":
            continue
        at = int(element.get("index", 0)) * ELEM_DEF_STRIDE
        if at + 4 > len(data):
            continue
        flags = int.from_bytes(data[at:at + 4], "little")
        if flags & T5_COLLISION_BITS:
            data[at:at + 4] = (flags & ~T5_COLLISION_BITS).to_bytes(4, "little")
            changed += 1
    if changed:
        elems_path.write_bytes(bytes(data))
    return changed
