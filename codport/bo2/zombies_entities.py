"""
The entities Black Ops II's zombie mode looks for, made from the ones a Black Ops map has.

**The mystery box.** Measured 2026-09-17 in `_zm_magicbox`:

    init()               level.chests = getstructarray( "treasure_chest_use", "targetname" );
    get_chest_pieces()   self.zbarrier = getent( self.script_noteworthy + "_zbarrier", "script_noteworthy" );

A Black Ops map has a `trigger_use` named `treasure_chest_use` targeting its lid, the lid
targeting a weapon-spawn origin, the origin targeting the box itself -- the chain Black Ops'
own `_zombiemode_weapons` walks. Black Ops II finds neither the struct nor the ZBarrier, so
`level.chests` is empty and the box never exists. Each chest gets, at the box model's place,
a `treasure_chest_use` struct carrying its name and cost and a `zmcore_MagicBox` ZBarrier
named `<chest>_zbarrier` with the board and animation set stock zm_nuked gives its own.
Black Ops' lid and box models are dropped: Black Ops II's crate stands there instead.

**Windows.** `_zm_blockers` tears and repairs a barrier only through a ZBarrier
(`getzbarriernumattackslots`, `setzbarrierpiecestate`); without one a zombie reports "Could
not find an attack spot" and gives up, so zombies only ever came out of the ground. Each
`exterior_goal` gets a `zmcore_BasicWoodBarrier` named by the goal's `target`. Placement is
stock zm_transit's, measured on its 38 barriers: the window frame stands 35-44 units in front
of its ZBarrier and 31 below, the goal 3 units behind it and 4 lower. So the ZBarrier goes 40
units out from the Black Ops window struct (6 above it: Black Ops' planks start 25 below the
struct, stock is sill + 31) and the goal 3 behind that. Black Ops' own planks are removed by
`blocker_init` itself once a ZBarrier is present.

**Where the ZBarrier stands.** On the ground, outside: Black Ops II plays the zombies' attack and
climb-in animations at its origin and angles (`_zm_spawner::zombie_goto_entrance`: `animscripted(
zbarrier.origin, zbarrier.angles, "zm_barricade_enter", ...)`) and puts their attack spots on the
ground below it (`_zm_blockers::blocker_attack_spots`). Stock zm_transit, 38 windows: the ZBarrier
sits on the window's negotiation node, 2 above the nearest path node (median), the goal 3 behind and
4 below it, the struct 44 ahead and 8 below. Black Ops lays its goal and struct out the same way (the
struct 47-48 ahead of the goal and 4 lower, the goal on the ground: 2 below the nearest path node).
v51-v71 stood it on the planks' centre, 30 above the ground in the window: zombies animated from
mid-air, their attack spots landed on the sill, and some stood behind the barriers for good (v71).

**Where the boards go.** At the collision model's `tag_board_1..6`, 27.5-33.5 ahead, 10-52 up (under
`tag_animate`, whose base pose turns them forward; the repair animations end on them). So the
ZBarrier goes where the tags' mean (`BOARD_TAGS_MEAN`) lands across the centre of Black Ops' planks
and, in height, 4 above the goal. (An earlier reading of `o_zombie_board_N_repair` put the boards'
rest at the origin; it took the quantised tracks' scale for their offset, and the ZBarrier followed
the planks up into the window.)

Neither has been seen working in game yet (zombie_coast: boards drew and could be torn; the
box spun but its lid did not open, 2026-09-19).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Iterable

from codport.codir.common import Transform, Vec3
from codport.codir.entity import CodirEntity, EntityRole

MAGICBOX_ZBARRIER = "zmcore_magicbox"
MAGICBOX_KEYS: dict[str, str] = {
    "classname": "zbarrier_zmcore_MagicBox",
    "type": "zmcore_MagicBox",
    "barrieranimtime": "1",
    "showalternatemodel": "0",
    "showupgradedmodel": "0",
    "zbarriernumboards": "5",
    "zbarrierboardmodel1": "p6_anim_zm_magic_box_fake",
    "zbarriertearanim1": "o_zombie_magic_box_fake_idle_twitch_b",
    "zbarrierboardanim1": "o_zombie_magic_box_fake_idle_twitch_a",
    "zbarrierboardmodel2": "p6_anim_zm_magic_box",
    "zbarriertearanim2": "o_zombie_magic_box_arrive",
    "zbarrierboardanim2": "o_zombie_magic_box_leave",
    "zbarrierboardmodel3": "p6_anim_zm_magic_box",
    "zbarriertearanim3": "o_zombie_magic_box_open",
    "zbarrierboardanim3": "o_zombie_magic_box_close",
    "zbarrierboardmodel4": "tag_origin",
    "zbarriertearanim4": "o_zombie_magic_box_weapon_rise",
    "zbarrierboardanim4": "o_zombie_magic_box_teddy_rise",
    "zbarrierboardmodel5": "tag_origin",
    "zbarriertearanim5": "o_zombie_magic_box_weapon_dual_rise",
    "zbarrierboardanim5": "o_zombie_magic_box_teddy_rise",
}
MAGICBOX_MODELS = ("p6_anim_zm_magic_box", "p6_anim_zm_magic_box_fake", "zombie_teddybear")

WINDOW_ZBARRIER = "zmcore_basicwoodbarrier"
BOARD_MODELS = tuple(f"p6_anim_zm_barricade_board_0{i}" for i in range(1, 7))
BOARD_UPGRADED = tuple(m + "_upgrade" for m in BOARD_MODELS)
BOARD_COLLISION = "p6_anim_zm_barricade_board_collision"
BOARD_PULL = tuple(f"o_zombie_board_{i}_pull" for i in range(1, 7))
BOARD_REPAIR = tuple(f"o_zombie_board_{i}_repair" for i in range(1, 7))

#: Stock zm_transit's barrier geometry (see the module docstring).
BOARDS_AHEAD = 40.0
ABOVE_WINDOW_STRUCT = 6.0
#: Mean of the collision model's `tag_board_1..6` in the ZBarrier's frame (forward, left, up): where
#: Black Ops II's boards stand relative to its origin (tags under `tag_animate`, whose base pose turns
#: them forward; forward 27.5-33.5, left -16..9, up 10-52).
BOARD_TAGS_MEAN = (30.83, -1.17, 33.0)
GOAL_BEHIND = 3.0
GOAL_DROP = 4.0

#: How far from a chest trigger its box model may be when the target chain is broken.
BOX_SEARCH_RADIUS = 128.0

ADDED = "codport_zombies"


def _anims(keys: dict[str, str]) -> set[str]:
    # Only the board animation keys: `barrieranimtime` is a number, not an animation.
    return {v for k, v in keys.items() if k.startswith(("zbarriertearanim", "zbarrierboardanim")) and v}


MAGICBOX_ANIMS = frozenset(_anims(MAGICBOX_KEYS))


def window_keys(targetname: str) -> dict[str, str]:
    keys = {
        "classname": "zbarrier_zmcore_BasicWoodBarrier",
        "type": "zmcore_BasicWoodBarrier",
        "targetname": targetname,
        "barrieranimtime": "0",
        "showalternatemodel": "0",
        "showupgradedmodel": "0",
        "zbarriernumboards": "6",
    }
    for i in range(6):
        keys[f"zbarrierboardmodel{i + 1}"] = BOARD_MODELS[i]
        keys[f"zbarrierupgradedboardmodel{i + 1}"] = BOARD_UPGRADED[i]
        keys[f"zbarriertearanim{i + 1}"] = BOARD_PULL[i]
        keys[f"zbarrierboardanim{i + 1}"] = BOARD_REPAIR[i]
    return keys


@dataclass
class ZombiesEntityResult:
    entities: list[CodirEntity]
    chests: list[str] = field(default_factory=list)
    aligned: list[str] = field(default_factory=list)
    """Windows whose barrier was placed on Black Ops' own planks (the rest used the struct)."""
    windows: list[str] = field(default_factory=list)
    removed: int = 0
    skipped: dict[str, str] = field(default_factory=dict)
    zone: dict[str, set[str]] = field(default_factory=lambda: {"zbarrier": set(), "xmodel": set(), "xanim": set()})


def _point(classname: str, origin: Vec3, angles: Vec3, keys: dict[str, str]) -> CodirEntity:
    keys = dict(keys, classname=classname)
    keys[ADDED] = "1"
    return CodirEntity(
        classname=classname,
        role=EntityRole.SCRIPT_ANCHOR,
        transform=Transform(origin=Vec3(origin.x, origin.y, origin.z), angles=Vec3(angles.x, angles.y, angles.z)),
        keys=keys,
    )


def _distance(a: Vec3, b: Vec3) -> float:
    return math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))


def _by_targetname(entities: Iterable[CodirEntity]) -> dict[str, list[CodirEntity]]:
    out: dict[str, list[CodirEntity]] = {}
    for e in entities:
        if e.targetname:
            out.setdefault(e.targetname, []).append(e)
    return out


def _box_parts(chest: CodirEntity, names: dict[str, list[CodirEntity]],
               entities: list[CodirEntity]) -> tuple[CodirEntity | None, list[CodirEntity]]:
    """The box model a chest stands on, and every Black Ops model of the box to remove."""
    parts: list[CodirEntity] = []
    base = None
    current = chest
    for _ in range(3):  # lid -> weapon spawn -> box, as Black Ops' treasure_chest_init walks it
        nxt = next(iter(names.get(current.target, [])), None) if current.target else None
        if nxt is None:
            break
        if nxt.classname == "script_model":
            parts.append(nxt)
            if "lid" not in nxt.model:
                base = nxt
        current = nxt
    if base is None:
        near = [e for e in entities if e.classname == "script_model" and "treasure_box" in e.model
                and "lid" not in e.model
                and _distance(e.transform.origin, chest.transform.origin) <= BOX_SEARCH_RADIUS]
        near.sort(key=lambda e: _distance(e.transform.origin, chest.transform.origin))
        if near:
            base = near[0]
            parts.append(base)
    return base, parts


def _axis(angles: Vec3) -> tuple[tuple[float, float, float], ...]:
    """(forward, left, up) of Call of Duty pitch/yaw/roll in degrees."""
    pitch, yaw, roll = (math.radians(a) for a in (angles.x, angles.y, angles.z))
    cp, sp, cy, sy, cr, sr = math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw), math.cos(roll), math.sin(roll)
    forward = (cp * cy, cp * sy, -sp)
    right = (-sr * sp * cy + cr * sy, -sr * sp * sy - cr * cy, -sr * cp)
    up = (cr * sp * cy + sr * sy, cr * sp * sy - sr * cy, cr * cp)
    return forward, (-right[0], -right[1], -right[2]), up


def _plank_centre(members: Iterable[CodirEntity], bounds: list | None) -> Vec3 | None:
    """Centre of the world-space box around a window's Black Ops board planks, when known."""
    if not bounds:
        return None
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    found = False
    for member in members:
        if member.classname != "script_brushmodel" or member.keys.get("script_parameters") != "board":
            continue
        model = str(member.keys.get("model") or "")
        try:
            index = int(model[1:]) if model.startswith("*") else -1
        except ValueError:
            continue
        if not 0 <= index < len(bounds):
            continue
        mins, maxs = bounds[index]
        o = member.transform.origin
        for i, (axis_lo, axis_hi, at) in enumerate(zip((mins.x, mins.y, mins.z), (maxs.x, maxs.y, maxs.z), (o.x, o.y, o.z))):
            lo[i] = min(lo[i], at + axis_lo)
            hi[i] = max(hi[i], at + axis_hi)
        found = True
    if not found:
        return None
    return Vec3((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)


def add_zombies_entities(entities: Iterable[CodirEntity], boxes: bool = True,
                         windows: bool = True, brush_bounds: list | None = None) -> ZombiesEntityResult:
    """
    Add the box and window ZBarriers Black Ops II needs; drop Black Ops' box models.

    `brush_bounds` are the source's brush-model bounds (mins, maxs), local to the entity origin and
    indexed as entities name them (`*17`); with them the window boards land on Black Ops' planks.
    """
    ents = [e for e in entities if e.keys.get(ADDED) != "1"]
    names = _by_targetname(ents)
    result = ZombiesEntityResult(entities=[])
    remove: set[int] = set()
    added: list[CodirEntity] = []

    if boxes:
        for chest in [e for e in ents if e.targetname == "treasure_chest_use" and e.classname != "script_struct"]:
            name = chest.keys.get("script_noteworthy", "")
            if not name:
                result.skipped[f"chest at {chest.transform.origin}"] = "no script_noteworthy to name it by"
                continue
            base, parts = _box_parts(chest, names, ents)
            if base is None:
                result.skipped[name] = "no box model found for it"
                continue
            struct_keys = {"targetname": "treasure_chest_use", "script_noteworthy": name,
                           "zombie_cost": chest.keys.get("zombie_cost", "950")}
            if "start_exclude" in chest.keys:
                struct_keys["start_exclude"] = chest.keys["start_exclude"]
            origin, angles = base.transform.origin, base.transform.angles
            added.append(_point("script_struct", origin, angles, struct_keys))
            added.append(_point(MAGICBOX_KEYS["classname"], origin, angles,
                                dict(MAGICBOX_KEYS, script_noteworthy=f"{name}_zbarrier")))
            remove.update(id(p) for p in parts)
            # Black Ops' own chest trigger and its "box is not here" rubble (`<chest>_rubble`, the
            # bear pile) go too. Black Ops II's box is a unitrigger on the struct and its away state
            # is the ZBarrier's teddy piece; it never shows or hides rubble. zombie_coast v71 kept both:
            # the bear pile stood in every box, and the hint-less trigger answered the use key from
            # some angles with MISSING_ACTIVATE_TRIGGER_TEXT, so the box could not be used from there.
            if chest.classname.startswith("trigger_"):
                remove.add(id(chest))
            remove.update(id(e) for e in ents if e.keys.get("script_noteworthy") == f"{name}_rubble"
                          and _distance(e.transform.origin, chest.transform.origin) <= BOX_SEARCH_RADIUS)
            result.chests.append(name)
        if result.chests:
            result.zone["zbarrier"].add(MAGICBOX_ZBARRIER)
            result.zone["xmodel"].update(MAGICBOX_MODELS)
            result.zone["xanim"].update(MAGICBOX_ANIMS)

    if windows:
        for goal in [e for e in ents if e.targetname == "exterior_goal"]:
            target = goal.target
            anchor = next((m for m in names.get(target, []) if m.classname == "script_struct"), None) if target else None
            if anchor is None:
                result.skipped[target or f"goal at {goal.transform.origin}"] = "no window struct to place the barrier at"
                continue
            if any(m.classname.startswith("zbarrier_") for m in names.get(target, [])):
                continue  # the map already has Black Ops II's own
            window, spot = anchor.transform.origin, goal.transform.origin
            dx, dy = window.x - spot.x, window.y - spot.y
            length = math.hypot(dx, dy)
            if length < 1e-3:
                result.skipped[target] = "its goal stands on the window"
                continue
            fx, fy = dx / length, dy / length
            yaw = goal.transform.angles.y
            gx, gy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
            if gx * fx + gy * fy < 0.99:  # the goal does not face its window; face it
                yaw = math.degrees(math.atan2(fy, fx))
            else:
                fx, fy = gx, gy
            barrier = Vec3(window.x - fx * BOARDS_AHEAD, window.y - fy * BOARDS_AHEAD, window.z + ABOVE_WINDOW_STRUCT)
            # Yaw only, as every stock ZBarrier: the zombies' attack and climb animations play at its
            # origin and angles, and a pitched one tilts them.
            angles = Vec3(0.0, yaw, 0.0)
            centre = _plank_centre(names.get(target, []), brush_bounds)
            if centre is not None:
                # Across: the boards' tags centred on Black Ops' planks. Up: on the ground the
                # zombies walk, 4 above the goal as in stock (the goal is Black Ops' own, on the
                # ground in both games: 2 below the nearest path node, median of 32 and of 38).
                forward, left, _up = _axis(angles)
                offset = [BOARD_TAGS_MEAN[0] * forward[i] + BOARD_TAGS_MEAN[1] * left[i] for i in range(2)]
                barrier = Vec3(centre.x - offset[0], centre.y - offset[1], spot.z + GOAL_DROP)
                fx, fy = forward[0], forward[1]
                result.aligned.append(target)
            added.append(_point("zbarrier_zmcore_BasicWoodBarrier", barrier, angles, window_keys(target)))
            goal.keys["codport_source_origin"] = f"{spot.x:g} {spot.y:g} {spot.z:g}"
            goal.transform = Transform(
                origin=Vec3(barrier.x - fx * GOAL_BEHIND, barrier.y - fy * GOAL_BEHIND, barrier.z - GOAL_DROP),
                angles=goal.transform.angles, scale=goal.transform.scale)
            result.windows.append(target)
        if result.windows:
            result.zone["zbarrier"].add(WINDOW_ZBARRIER)
            result.zone["xmodel"].update(BOARD_MODELS + BOARD_UPGRADED + (BOARD_COLLISION,))
            result.zone["xanim"].update(BOARD_PULL + BOARD_REPAIR)

    result.entities = [e for e in ents if id(e) not in remove] + added
    result.removed = len(remove)
    return result


# ---- sound keys on entities ------------------------------------------------------------------------

#: `add_sound( "key", "alias" )` in a Black Ops zombies script.
_ADD_SOUND = re.compile(r'\badd_sound\s*\(\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\)', re.IGNORECASE)


def add_sound_table(sources: Iterable[str]) -> dict[str, str]:
    """The map's `add_sound( key, alias )` table, read from its Black Ops scripts."""
    table: dict[str, str] = {}
    for text in sources:
        for key, alias in _ADD_SOUND.findall(text or ""):
            table[key] = alias
    return table


def resolve_sound_keys(entities: Iterable[CodirEntity], table: dict[str, str]) -> list[str]:
    """
    An entity's `script_sound` that names an `add_sound` key, as the alias it stands for.

    Black Ops played a door's `script_sound` through its sound table (`play_sound_at_pos( ref )`
    looks `level.zombie_sounds[ ref ]` up); Black Ops II's `_zm_blockers::door_activate` plays it as
    the alias itself (`playsoundatposition( self.script_sound, ... )`). zombie_coast's doors carry
    `ship_door`, `lighthouse_double_door`, `ship_container_door` -- keys of its `add_sound` table --
    so every door opened in silence. The script side registers each alias as its own key too
    (`codport.gsc.map_patches`), so Black Ops II's key lookups still find a rewritten entity.
    """
    changed: list[str] = []
    for entity in entities:
        key = entity.keys.get("script_sound")
        alias = table.get(key) if key else None
        if alias and alias != key:
            entity.keys["script_sound"] = alias
            changed.append(f"{entity.targetname or entity.classname}: {key} -> {alias}")
    return changed
