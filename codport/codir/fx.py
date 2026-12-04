"""
CODIR effect.

A description of an effect as a set of emitters: each spawning some number of
things per second, each living for so long, moving at some velocity under some
gravity, changing size/colour/alpha over its life.

This is the *lossy* representation. It is used for reporting, and for effects
whose source binary could not be decoded. It is deliberately not how T5 effects
are ported.

This module used to state that "the FxEffectDef struct changed shape in every
generation ... byte-level translation is not viable". For T5 to T6 that is
false, and it had never been checked: `FxElemDef` is 292 bytes in both games
with all 45 fields at identical offsets and identical `FxElemType` ordinals,
which `FxEffectDefDumperT5.cpp` now asserts at compile time. Only the top-level
`FxEffectDef` differs. So a T5 effect is carried across as a verbatim copy of
its element array with the asset pointers re-resolved by name, preserving every
spawn rate, curve and collision box exactly rather than approximating them.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from codport.codir.common import CodirAsset, Vec3


class ElementType(enum.StrEnum):
    """Normalised emitter kinds, covering IW3..T6 element tables."""

    BILLBOARD_SPRITE = "billboard_sprite"
    ORIENTED_SPRITE = "oriented_sprite"
    ROTATED_SPRITE = "rotated_sprite"
    TAIL = "tail"
    TRAIL = "trail"
    LINE = "line"
    CLOUD = "cloud"
    MODEL = "model"
    LIGHT = "light"
    SPOT_LIGHT = "spot_light"
    SOUND = "sound"
    DECAL = "decal"
    FLARE = "flare"
    SPARK_FOUNTAIN = "spark_fountain"
    SHOCKWAVE = "shockwave"
    OMNI_LIGHT = "omni_light"
    RUNNER = "runner"
    """Spawns another effect. The child is a real dependency."""
    UNKNOWN = "unknown"

    @classmethod
    def parse(cls, name: Any) -> "ElementType":
        """
        The element type a dumped effect's `elemTypeName` refers to.

        Two vocabularies meet here. OpenAssetTools writes the engine's own
        `FxElemType` spelling, which orders the words the other way round --
        `sprite_billboard` where this enum says `billboard_sprite` -- so a
        dumped name cannot simply be cast, and casting it anyway would quietly
        yield UNKNOWN for three of the seven kinds that draw a material.

        Unrecognised names return UNKNOWN rather than raising: a newer dumper
        naming a kind we have never seen is not a reason to abandon the port.
        """
        if isinstance(name, cls):
            return name
        text = str(name or "").strip().lower()
        if not text:
            return cls.UNKNOWN
        alias = _DUMPER_ELEMENT_TYPES.get(text)
        if alias is not None:
            return alias
        try:
            return cls(text)
        except ValueError:
            return cls.UNKNOWN


#: OpenAssetTools' `elemTypeName` spellings that differ from this vocabulary.
#: Taken from `ElemTypeName()` in FxEffectDefDumperT5/T6.cpp, which are the
#: same table in both games.
_DUMPER_ELEMENT_TYPES: dict[str, ElementType] = {
    "sprite_billboard": ElementType.BILLBOARD_SPRITE,
    "sprite_oriented": ElementType.ORIENTED_SPRITE,
    "sprite_rotated": ElementType.ROTATED_SPRITE,
}


@dataclass(slots=True)
class Range:
    """A min/max pair. COD FX randomise almost every property in a range."""

    base: float = 0.0
    amplitude: float = 0.0

    @property
    def minimum(self) -> float:
        return self.base

    @property
    def maximum(self) -> float:
        return self.base + self.amplitude

    def to_dict(self) -> dict[str, float]:
        return {"base": self.base, "amplitude": self.amplitude}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Range":
        if not d:
            return cls()
        return cls(base=d.get("base", 0.0), amplitude=d.get("amplitude", 0.0))


@dataclass(slots=True)
class Keyframe:
    """One point on a property curve over the element's normalised lifetime."""

    time: float = 0.0
    """0..1 through the element's life."""
    value: list[float] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"time": self.time, "value": self.value}

    @classmethod
    def from_dict(cls, d: dict) -> "Keyframe":
        return cls(time=d.get("time", 0.0), value=list(d.get("value") or []))


@dataclass(slots=True)
class FxElement:
    """One emitter inside an effect."""

    name: str = ""
    type: ElementType = ElementType.UNKNOWN

    spawn_count: Range = field(default_factory=Range)
    spawn_rate: float = 0.0
    """Per second. 0 means a one-shot burst of `spawn_count`."""
    spawn_delay: Range = field(default_factory=Range)
    lifespan: Range = field(default_factory=Range)
    looping: bool = False
    loop_count: int = 0

    velocity: Vec3 = field(default_factory=Vec3)
    velocity_random: Vec3 = field(default_factory=Vec3)
    gravity: float = 0.0
    drag: float = 0.0

    size_start: Range = field(default_factory=Range)
    size_end: Range = field(default_factory=Range)
    rotation: Range = field(default_factory=Range)
    rotation_rate: Range = field(default_factory=Range)

    color_curve: list[Keyframe] = field(default_factory=list)
    alpha_curve: list[Keyframe] = field(default_factory=list)
    size_curve: list[Keyframe] = field(default_factory=list)

    materials: list[str] = field(default_factory=list)
    model: str = ""
    sound_alias: str = ""
    child_effect: str = ""

    atlas_columns: int = 1
    atlas_rows: int = 1
    atlas_fps: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": str(self.type),
            "spawn_count": self.spawn_count.to_dict(),
            "spawn_rate": self.spawn_rate,
            "spawn_delay": self.spawn_delay.to_dict(),
            "lifespan": self.lifespan.to_dict(),
            "looping": self.looping,
            "loop_count": self.loop_count,
            "velocity": self.velocity.to_list(),
            "velocity_random": self.velocity_random.to_list(),
            "gravity": self.gravity,
            "drag": self.drag,
            "size_start": self.size_start.to_dict(),
            "size_end": self.size_end.to_dict(),
            "rotation": self.rotation.to_dict(),
            "rotation_rate": self.rotation_rate.to_dict(),
            "color_curve": [k.to_dict() for k in self.color_curve],
            "alpha_curve": [k.to_dict() for k in self.alpha_curve],
            "size_curve": [k.to_dict() for k in self.size_curve],
            "materials": self.materials,
            "model": self.model,
            "sound_alias": self.sound_alias,
            "child_effect": self.child_effect,
            "atlas_columns": self.atlas_columns,
            "atlas_rows": self.atlas_rows,
            "atlas_fps": self.atlas_fps,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "FxElement":
        e = cls(name=d.get("name", ""), type=ElementType(d.get("type", "unknown")))
        e.spawn_count = Range.from_dict(d.get("spawn_count"))
        e.spawn_rate = d.get("spawn_rate", 0.0)
        e.spawn_delay = Range.from_dict(d.get("spawn_delay"))
        e.lifespan = Range.from_dict(d.get("lifespan"))
        e.looping = d.get("looping", False)
        e.loop_count = d.get("loop_count", 0)
        e.velocity = Vec3.parse(d.get("velocity"))
        e.velocity_random = Vec3.parse(d.get("velocity_random"))
        e.gravity = d.get("gravity", 0.0)
        e.drag = d.get("drag", 0.0)
        e.size_start = Range.from_dict(d.get("size_start"))
        e.size_end = Range.from_dict(d.get("size_end"))
        e.rotation = Range.from_dict(d.get("rotation"))
        e.rotation_rate = Range.from_dict(d.get("rotation_rate"))
        e.color_curve = [Keyframe.from_dict(k) for k in d.get("color_curve", [])]
        e.alpha_curve = [Keyframe.from_dict(k) for k in d.get("alpha_curve", [])]
        e.size_curve = [Keyframe.from_dict(k) for k in d.get("size_curve", [])]
        e.materials = list(d.get("materials") or [])
        e.model = d.get("model", "")
        e.sound_alias = d.get("sound_alias", "")
        e.child_effect = d.get("child_effect", "")
        e.atlas_columns = d.get("atlas_columns", 1)
        e.atlas_rows = d.get("atlas_rows", 1)
        e.atlas_fps = d.get("atlas_fps", 0.0)
        return e


@dataclass
class CodirEffect(CodirAsset):
    kind: str = "fx"

    elements: list[FxElement] = field(default_factory=list)
    total_duration: float = 0.0
    decoded: bool = False
    """
    False when the source FX binary could not be decoded and only the effect's
    name and its references are known. A non-decoded effect is still tracked as
    a dependency so nothing references a missing asset, but it is reported as
    unconverted rather than pretended into existence.
    """

    def materials(self) -> list[str]:
        out: list[str] = []
        for e in self.elements:
            for m in e.materials:
                if m not in out:
                    out.append(m)
        return out

    def child_effects(self) -> list[str]:
        return [e.child_effect for e in self.elements if e.child_effect]

    def sounds(self) -> list[str]:
        return [e.sound_alias for e in self.elements if e.sound_alias]

    def to_dict(self) -> dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "elements": [e.to_dict() for e in self.elements],
                "element_count": len(self.elements),
                "total_duration": self.total_duration,
                "decoded": self.decoded,
                "materials": self.materials(),
                "child_effects": self.child_effects(),
                "sounds": self.sounds(),
            }
        )
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CodirEffect":
        fx = cls()
        fx.load_base(d)
        fx.elements = [FxElement.from_dict(e) for e in d.get("elements", [])]
        fx.total_duration = d.get("total_duration", 0.0)
        fx.decoded = d.get("decoded", False)
        return fx
