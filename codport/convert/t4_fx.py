"""
World at War's effects as codport FX packages, the form the Black Ops path builds Black Ops II effects from.

The Black Ops path reads `fxpkg/<name>/` (codport.formats.fxpkg): `effect.json` plus `elems.bin`, Black Ops'
FxElemDef array verbatim -- byte for byte Black Ops II's, 292 bytes -- and the velocity, visual-state
and trail sample runs. The world linker's FxLoaderT6 rebuilds the effect from them. World at War's
effects come out of the B2W dumper as `fx/<name>.w2bfx.json`, its own FxEffectDef as fields, so this
packs each element into Black Ops II's layout and writes the same package, column for column as
FxEffectDefDumperT5 (codport's OAT fork) writes Black Ops'.

What differs from Black Ops, read off World at War's own definitions (OAT T4_Assets.h) and its data:

* **Element types** are numbered differently. World at War has no rotated sprite or line and has a
  spark cloud: billboard 0, oriented 1, tail 2, trail 3, cloud 4, spark cloud 5, model 6, omni light 7,
  spot light 8, sound 9, decal 10, runner 11. Black Ops II's: billboard 0, oriented 1, rotated 2, tail 3,
  line 4, trail 5, cloud 6, model 7, omni 8, spot 9, sound 10, decal 11, runner 12. Black Ops II has no
  spark cloud; it is drawn as a cloud.
* **Flags** are in Black Ops' layout: over the 296 elements of the 64 effects both games ship under one
  name, 292 carry identical flags (the other four are one-off edits). So they are moved as FxLoaderT6
  moves Black Ops' (T5_ELEM_FLAG_BITS), here, and the package says `sourceGame` T4 so the loader takes
  them as written.
* **Colours** are blue first (the candle's flame `[118, 197, 255]`), as Black Ops' are; written red first,
  as FxLoaderT6 swaps Black Ops'.
* World at War has no `rotationAxis`, wind fade or pivot: zero, which is what Black Ops'
  own copies of World at War's effects carry.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

#: FxLoaderT6's T5_ELEM_FLAG_BITS: where each Black Ops (and World at War) element flag bit lives in Black
#: Ops II, -1 for none.
T5_ELEM_FLAG_BITS: tuple[int, ...] = (
    0, 1, 2, 3, 4, 5, 6, 7,
    9, 10, 11, 12,
    13,
    14,
    -1,
    17,
    -1,
    -1, -1,
    19, 20,
    21, 22, 23,
    24, 25, 26, 27, 28, 29, 30, 31,
)

#: World at War element type -> Black Ops II's.
T4_TO_T6_ELEM_TYPE: dict[int, int] = {0: 0, 1: 1, 2: 3, 3: 5, 4: 6, 5: 6, 6: 7, 7: 8, 8: 9, 9: 10, 10: 11, 11: 12}
T6_ELEM_TYPE_NAMES: dict[int, str] = {
    0: "sprite_billboard", 1: "sprite_oriented", 2: "sprite_rotated", 3: "tail", 4: "line", 5: "trail",
    6: "cloud", 7: "model", 8: "omni_light", 9: "spot_light", 10: "sound", 11: "decal", 12: "runner",
}
#: The visual kind a Black Ops II element type carries (FxEffectDefDumperT5 KindForElemType).
VISUAL_KINDS: dict[int, str] = {0: "material", 1: "material", 2: "material", 3: "material", 4: "material",
                                5: "material", 6: "material", 7: "model", 12: "effect", 10: "sound"}
T4_SPARK_CLOUD = 5
T6_DECAL = 11
T6_TRAIL = 5
#: The trail a World at War trail element is given when its dump carries none. B2W's dumper writes no
#: FxTrailDef (all 130 trail elements of Nuketown's effects: `"trail": null`), and Black Ops II draws a
#: trail element through its trail pointer unchecked: Nuketown crashed in game reading address 8
#: (t6zm 0x817042, `mov eax, [elem+0x100]; mov eax, [eax+8]`). A flat ribbon -- two cross-section points,
#: one segment -- draws the element as a strip along its path.
DEFAULT_TRAIL: dict = {
    "scrollTimeMsec": 0, "repeatDist": 256, "splitDist": 64,
    "verts": [{"pos": [-1.0, 0.0], "normal": [0.0, 1.0], "texCoord": 0.0},
              {"pos": [1.0, 0.0], "normal": [0.0, 1.0], "texCoord": 1.0}],
    "inds": [0, 1],
}

ELEM_DEF = struct.Struct("<i 8s 2f 2f 2f f 2i 2i 6f 2f 2f 6f 6f 2f I 2f 2f 6B H f 4B 3I 3f 3f 3I 2f 2f I I 2B 2x 4H 8s I 2f")
assert ELEM_DEF.size == 292, ELEM_DEF.size
VEL_SAMPLE = struct.Struct("<24f")       # local {velocity, totalDelta} then world, each base[3] amplitude[3]
VIS_STATE = struct.Struct("<4B f f 2f f")
TRAIL_VERTEX = struct.Struct("<5f")
PACKAGE_VERSION = 1
#: The high byte of Black Ops' atlas entryCountAndIndexRange: 0x02 on every element of the shared effects.
ATLAS_INDEX_RANGE_HIGH = 0x0200
#: The element union Black Ops carries on every shared-name element (two floats, 1.0).
ELEM_U_DEFAULT = struct.pack("<2f", 1.0, 1.0)


def remap_flags(flags: int) -> int:
    """A World at War (Black Ops layout) element's flags in Black Ops II's (FxLoaderT6 RemapT5ElemFlags)."""
    out = 0
    for bit, target in enumerate(T5_ELEM_FLAG_BITS):
        if (flags >> bit) & 1 and target >= 0:
            out |= 1 << target
    return out - (1 << 32) if out >= 1 << 31 else out


def flat(name: str) -> str:
    """The package directory for an effect (codport.convert.shared_fx.flat)."""
    return name.replace("\\", "/").replace("/", "@")


def _range(value: Any) -> tuple[float, float]:
    if isinstance(value, dict):
        return float(value.get("base", 0.0)), float(value.get("amplitude", 0.0))
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return float(value[0]), float(value[1])
    return 0.0, 0.0


def _ranges(value: Any, count: int) -> list[float]:
    items = list(value or [])[:count]
    items += [[0.0, 0.0]] * (count - len(items))
    return [v for item in items for v in _range(item)]


def _vec3(value: Any) -> list[float]:
    items = [float(v) for v in (value or [])][:3]
    return items + [0.0] * (3 - len(items))


def _red_first(color: Any) -> tuple[int, int, int, int]:
    """World at War's blue-first colour bytes in Black Ops II's red-first order."""
    c = [int(v) & 0xFF for v in (color or [])][:4]
    c += [0] * (4 - len(c))
    return c[2], c[1], c[0], c[3]


def _vis_state(state: dict[str, Any]) -> bytes:
    size = [float(v) for v in (state.get("size") or [])][:2]
    size += [0.0] * (2 - len(size))
    return VIS_STATE.pack(*_red_first(state.get("color")), float(state.get("rotationDelta", 0.0)),
                          float(state.get("rotationTotal", 0.0)), *size, float(state.get("scale", 0.0)))


def _vel_sample(sample: dict[str, Any]) -> bytes:
    values: list[float] = []
    for frame in ("local", "world"):
        part = sample.get(frame) or {}
        for key in ("velocity", "totalDelta"):
            r = part.get(key) or {}
            values += _vec3(r.get("base")) + _vec3(r.get("amplitude"))
    return VEL_SAMPLE.pack(*values)


def _visuals(element: dict[str, Any], t6_type: int) -> dict[str, Any]:
    entries = list(element.get("visuals") or [])
    if t6_type == T6_DECAL:
        marks = []
        for entry in entries:
            materials = list((entry or {}).get("materials") or [])[:2]
            marks.append([str(m or "") for m in materials] + [""] * (2 - len(materials)))
        return {"kind": "mark", "marks": marks}
    kind = VISUAL_KINDS.get(t6_type, "none")
    if kind == "none":
        return {"kind": "none", "names": [""]}
    names = [str((entry or {}).get(kind) or "") for entry in entries] or [""]
    return {"kind": kind, "names": names}


def _effect_name(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "")
    return str(value or "")


@dataclass
class T4FxResult:
    packages: list[str] = field(default_factory=list)
    spark_clouds: int = 0
    skipped: list[str] = field(default_factory=list)


def convert_effect(data: dict[str, Any], out_root: Path, zone: str = "") -> str | None:
    """One World at War effect (its w2bfx JSON) written as `fxpkg/<name>/`; the package name, or None."""
    name = str(data.get("name") or "")
    elements_in = list(data.get("elemDefs") or [])
    if not name:
        return None
    folder = Path(out_root) / "fxpkg" / flat(name)
    folder.mkdir(parents=True, exist_ok=True)
    looping = int(data.get("elemDefCountLooping") or 0)
    elems = bytearray()
    vel = bytearray()
    vis = bytearray()
    trail_verts = bytearray()
    trail_inds = bytearray()
    manifest_elements = []
    for index, element in enumerate(elements_in):
        t4_type = int(element.get("elemType") or 0)
        t6_type = T4_TO_T6_ELEM_TYPE.get(t4_type, 0)
        spawn = element.get("spawnLooping") if index < looping else element.get("spawnOneShot")
        spawn_ints = [int(v) for v in (spawn or [0, 0])][:2] + [0] * (2 - len(list(spawn or [0, 0])[:2]))
        atlas = element.get("atlas") or {}
        vel_samples = list(element.get("velSamples") or [])
        vis_samples = list(element.get("visSamples") or [])
        visuals = _visuals(element, t6_type)
        visual_count = len(visuals.get("marks", visuals.get("names", [])))
        if visuals["kind"] == "none":
            visual_count = int(element.get("visualCount") or 0)
        elif visuals["kind"] == "mark":
            visuals["marks"] = [pair for pair in visuals["marks"] if any(pair)]
            visual_count = len(visuals["marks"])
        else:
            # A visual World at War names as "" is drawn by Black Ops II through a null pointer; an element
            # with no visual at all is legitimate (visualCount 0) and draws nothing, as World at War's did.
            visuals["names"] = [n for n in visuals["names"] if n]
            visual_count = len(visuals["names"])

        vel_section: dict[str, Any] = {"count": 0}
        if vel_samples:
            vel_section = {"count": len(vel_samples), "offset": len(vel)}
            for sample in vel_samples:
                vel += _vel_sample(sample)
        vis_section: dict[str, Any] = {"count": 0}
        if vis_samples:
            vis_section = {"count": len(vis_samples), "offset": len(vis)}
            for sample in vis_samples:
                vis += _vis_state(sample.get("base") or {}) + _vis_state(sample.get("amplitude") or {})

        trail_section: Any = None
        trail = element.get("trail")
        if t6_type == T6_TRAIL and not (isinstance(trail, dict) and trail.get("verts") and trail.get("inds")):
            trail = DEFAULT_TRAIL
        if isinstance(trail, dict):
            verts = list(trail.get("verts") or [])
            inds = [int(i) & 0xFFFF for i in (trail.get("inds") or [])]
            trail_section = {"scrollTimeMsec": int(trail.get("scrollTimeMsec") or 0),
                             "repeatDist": int(trail.get("repeatDist") or 0),
                             "splitDist": int(trail.get("splitDist") or 0),
                             "vertCount": len(verts), "vertOffset": len(trail_verts),
                             "indCount": len(inds), "indOffset": len(trail_inds)}
            for v in verts:
                pos = [float(x) for x in (v.get("pos") or [0, 0])][:2]
                normal = [float(x) for x in (v.get("normal") or [0, 0])][:2]
                trail_verts += TRAIL_VERTEX.pack(*pos, *normal, float(v.get("texCoord", 0.0)))
            trail_inds += struct.pack(f"<{len(inds)}H", *inds)

        elems += ELEM_DEF.pack(
            remap_flags(int(element.get("flags") or 0)),
            struct.pack("<2i", *spawn_ints),
            *_range(element.get("spawnRange")), *_range(element.get("fadeInRange")),
            *_range(element.get("fadeOutRange")), float(element.get("spawnFrustumCullRadius") or 0.0),
            *[int(v) for v in _range(element.get("spawnDelayMsec"))],
            *[int(v) for v in _range(element.get("lifeSpanMsec"))],
            *_ranges(element.get("spawnOrigin"), 3), *_range(element.get("spawnOffsetRadius")),
            *_range(element.get("spawnOffsetHeight")), *_ranges(element.get("spawnAngles"), 3),
            *_ranges(element.get("angularVelocity"), 3), *_range(element.get("initialRotation")),
            0,                                                     # rotationAxis: World at War has none
            *_range(element.get("gravity")), *_range(element.get("reflectionFactor")),
            *[int(atlas.get(k) or 0) & 0xFF for k in ("behavior", "index", "fps", "loopCount", "colIndexBits",
                                                       "rowIndexBits")],
            (int(atlas.get("entryCount") or 0) & 0xFF) | ATLAS_INDEX_RANGE_HIGH,
            float(element.get("windInfluence") or 0.0),
            t6_type & 0xFF, visual_count & 0xFF, max(len(vel_samples) - 1, 0) & 0xFF,
            max(len(vis_samples) - 1, 0) & 0xFF,
            0, 0, 0,                                               # sample and visual pointers: the loader's
            *_vec3(element.get("collMins")), *_vec3(element.get("collMaxs")),
            0, 0, 0,                                               # effect references: by name in the manifest
            *_range(element.get("emitDist")), *_range(element.get("emitDistVariance")),
            0, 0,                                                  # effectAttached, trail/extended
            int(element.get("sortOrder") or 0) & 0xFF, int(element.get("lightingFrac") or 0) & 0xFF,
            0, 0, 0, 0,                                            # alpha fade, wind: World at War has none
            ELEM_U_DEFAULT,                                        # every Black Ops element: (1.0, 1.0)
            0,                                                     # spawn sound pointer
            0.0, 0.0,                                              # billboard pivot
        )
        manifest_elements.append({
            "index": index, "elemType": t6_type, "elemTypeName": T6_ELEM_TYPE_NAMES.get(t6_type, "unknown"),
            "flags": remap_flags(int(element.get("flags") or 0)), "visualCount": visual_count,
            "sortOrder": int(element.get("sortOrder") or 0) & 0xFF,
            "lightingFrac": int(element.get("lightingFrac") or 0) & 0xFF,
            "velSamples": vel_section, "visSamples": vis_section, "visuals": visuals, "trail": trail_section,
            "effectOnImpact": _effect_name(element.get("effectOnImpact")),
            "effectOnDeath": _effect_name(element.get("effectOnDeath")),
            "effectEmitted": _effect_name(element.get("effectEmitted")),
            "effectAttached": "", "spawnSound": "",
        })

    def blob(file_name: str, data: bytes) -> str:
        if not data:
            return ""
        (folder / file_name).write_bytes(bytes(data))
        return file_name

    elems_section: dict[str, Any] = {"count": 0}
    if elements_in:
        (folder / "elems.bin").write_bytes(bytes(elems))
        elems_section = {"count": len(elements_in), "file": "elems.bin", "stride": ELEM_DEF.size}
    manifest = {
        "codportFxPackage": PACKAGE_VERSION, "asset": "fx", "sourceGame": "T4", "sourceZone": zone, "name": name,
        "flags": int(data.get("flags") or 0) & 0xFF, "efPriority": int(data.get("efPriority") or 0) & 0xFF,
        "totalSize": int(data.get("totalSize") or 0), "msecLoopingLife": int(data.get("msecLoopingLife") or 0),
        "elemDefCountLooping": looping, "elemDefCountOneShot": int(data.get("elemDefCountOneShot") or 0),
        "elemDefCountEmission": int(data.get("elemDefCountEmission") or 0),
        "boundingBoxDim": [0.0, 0.0, 0.0], "boundingSphere": [0.0, 0.0, 0.0, 0.0],
        "elems": elems_section,
        "velSamplesFile": blob("vel_samples.bin", vel), "visSamplesFile": blob("vis_samples.bin", vis),
        "trailVertsFile": blob("trail_verts.bin", trail_verts), "trailIndsFile": blob("trail_inds.bin", trail_inds),
        "elements": manifest_elements,
    }
    (folder / "effect.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return name


def convert_folder(root: Path, out_root: Path | None = None, zone: str = "") -> T4FxResult:
    """Every `fx/**/*.w2bfx.json` under `root` as a package in `out_root/fxpkg` (default: `root`)."""
    root = Path(root)
    out_root = Path(out_root) if out_root is not None else root
    result = T4FxResult()
    for path in sorted((root / "fx").rglob("*.w2bfx.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result.skipped.append(path.name)
            continue
        result.spark_clouds += sum(1 for e in data.get("elemDefs") or [] if int(e.get("elemType") or 0) == T4_SPARK_CLOUD)
        name = convert_effect(data, out_root, zone)
        if name:
            result.packages.append(name)
        else:
            result.skipped.append(path.name)
    return result
