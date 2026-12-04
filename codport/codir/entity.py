"""
CODIR entity.

Map entities are the gameplay layer: spawns, triggers, doors, lights, path
nodes, scripted props. They live in the `mapents` asset as a flat list of
key/value blocks in Radiant syntax:

    {
    "classname" "trigger_use"
    "origin" "128 -64 32"
    "targetname" "door_trigger"
    }

The classnames are NOT portable. `actor_zombie_ger_zombie` exists in Black Ops
but not in Black Ops II; `node_pathnode` exists in both but its key set differs.
So entities are normalised to a *role* -- what the entity does -- and the BO2
backend picks a classname that fulfils that role. A role with no BO2 classname
becomes a behaviour adapter (a scripted stand-in) rather than a silently
dropped entity.

Roles are deliberately coarse. Precision here would be false precision: the
only thing that ports reliably is intent.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field
from typing import Any, Iterator

from codport.codir.common import CodirAsset, Transform, Vec3


class EntityRole(enum.StrEnum):
    """What an entity is for, independent of which game it came from."""

    WORLDSPAWN = "worldspawn"
    PLAYER_SPAWN = "player_spawn"
    TEAM_SPAWN = "team_spawn"
    INTERMISSION = "intermission"

    ENEMY_SPAWNER = "enemy_spawner"
    AI_ACTOR = "ai_actor"
    PATH_NODE = "path_node"
    NAV_HINT = "nav_hint"

    STATIC_MODEL = "static_model"
    BRUSH_MODEL = "brush_model"
    SCRIPT_ANCHOR = "script_anchor"
    """script_struct / script_origin: a named point scripts look up."""

    TRIGGER_USE = "trigger_use"
    TRIGGER_TOUCH = "trigger_touch"
    TRIGGER_RADIUS = "trigger_radius"
    TRIGGER_DAMAGE = "trigger_damage"
    TRIGGER_HURT = "trigger_hurt"
    TRIGGER_LOOK = "trigger_look"

    DOOR = "door"
    WINDOW = "window"
    ELEVATOR = "elevator"
    TELEPORTER = "teleporter"
    SWITCH = "switch"
    INTERACTABLE = "interactable"
    PICKUP = "pickup"
    WEAPON_SPAWN = "weapon_spawn"
    OBJECTIVE = "objective"

    LIGHT = "light"
    CORONA = "corona"
    REFLECTION_PROBE = "reflection_probe"
    FX_EMITTER = "fx_emitter"
    SOUND_EMITTER = "sound_emitter"
    INFO_VOLUME = "info_volume"
    CLIP = "clip"
    ROPE = "rope"

    VEHICLE = "vehicle"
    TURRET = "turret"
    DESTRUCTIBLE = "destructible"

    UNKNOWN = "unknown"

    @property
    def is_trigger(self) -> bool:
        return self.value.startswith("trigger_")

    @property
    def is_gameplay(self) -> bool:
        """Roles that a "visual only" conversion may skip."""
        return self in _GAMEPLAY_ROLES


_GAMEPLAY_ROLES = frozenset({
    EntityRole.PLAYER_SPAWN, EntityRole.TEAM_SPAWN, EntityRole.INTERMISSION,
    EntityRole.ENEMY_SPAWNER, EntityRole.AI_ACTOR, EntityRole.PATH_NODE,
    EntityRole.NAV_HINT, EntityRole.TRIGGER_USE, EntityRole.TRIGGER_TOUCH,
    EntityRole.TRIGGER_RADIUS, EntityRole.TRIGGER_DAMAGE, EntityRole.TRIGGER_HURT,
    EntityRole.TRIGGER_LOOK, EntityRole.DOOR, EntityRole.WINDOW,
    EntityRole.ELEVATOR, EntityRole.TELEPORTER, EntityRole.SWITCH,
    EntityRole.INTERACTABLE, EntityRole.PICKUP, EntityRole.WEAPON_SPAWN,
    EntityRole.OBJECTIVE, EntityRole.VEHICLE, EntityRole.TURRET,
    EntityRole.DESTRUCTIBLE, EntityRole.SCRIPT_ANCHOR,
})


#: Exact classname -> role. Seeded from what actually appears in shipped IW3
#: through T6 maps. The BO2 database extends this at runtime by reading the
#: classnames present in the user's own BO2 install, so the table does not have
#: to be exhaustive to be correct.
CLASSNAME_ROLES: dict[str, EntityRole] = {
    "worldspawn": EntityRole.WORLDSPAWN,
    "info_player_start": EntityRole.PLAYER_SPAWN,
    "info_player_deathmatch": EntityRole.PLAYER_SPAWN,
    "mp_global_intermission": EntityRole.INTERMISSION,
    "info_intermission": EntityRole.INTERMISSION,
    "info_player_intermission": EntityRole.INTERMISSION,
    "info_corona_null": EntityRole.CORONA,
    "info_volume": EntityRole.INFO_VOLUME,
    "light": EntityRole.LIGHT,
    "light_spot": EntityRole.LIGHT,
    "light_omni": EntityRole.LIGHT,
    "reflection_probe": EntityRole.REFLECTION_PROBE,
    "script_model": EntityRole.STATIC_MODEL,
    "misc_model": EntityRole.STATIC_MODEL,
    "script_brushmodel": EntityRole.BRUSH_MODEL,
    "func_brush": EntityRole.BRUSH_MODEL,
    "script_struct": EntityRole.SCRIPT_ANCHOR,
    "script_origin": EntityRole.SCRIPT_ANCHOR,
    "info_null": EntityRole.SCRIPT_ANCHOR,
    "node_pathnode": EntityRole.PATH_NODE,
    "node_pathnode_climb": EntityRole.PATH_NODE,
    "node_guard": EntityRole.NAV_HINT,
    "node_cover_stand": EntityRole.NAV_HINT,
    "node_cover_crouch": EntityRole.NAV_HINT,
    "node_cover_left": EntityRole.NAV_HINT,
    "node_cover_right": EntityRole.NAV_HINT,
    "node_negotiation_begin": EntityRole.NAV_HINT,
    "node_negotiation_end": EntityRole.NAV_HINT,
    "node_door": EntityRole.NAV_HINT,
    "trigger_use": EntityRole.TRIGGER_USE,
    "trigger_use_touch": EntityRole.TRIGGER_USE,
    "trigger_multiple": EntityRole.TRIGGER_TOUCH,
    "trigger_once": EntityRole.TRIGGER_TOUCH,
    "trigger_radius": EntityRole.TRIGGER_RADIUS,
    "trigger_radius_use": EntityRole.TRIGGER_RADIUS,
    "trigger_damage": EntityRole.TRIGGER_DAMAGE,
    "trigger_hurt": EntityRole.TRIGGER_HURT,
    "trigger_lookat": EntityRole.TRIGGER_LOOK,
    "func_door": EntityRole.DOOR,
    "func_door_rotating": EntityRole.DOOR,
    "func_rotating": EntityRole.DOOR,
    "func_explosive": EntityRole.DESTRUCTIBLE,
    "misc_turret": EntityRole.TURRET,
    "rope": EntityRole.ROPE,
    "script_vehicle": EntityRole.VEHICLE,
    "misc_vehicle": EntityRole.VEHICLE,
}

#: Prefix rules applied when the exact name is unknown. Order matters.
_ROLE_PREFIXES: tuple[tuple[str, EntityRole], ...] = (
    ("actor_", EntityRole.AI_ACTOR),
    ("node_", EntityRole.NAV_HINT),
    ("trigger_", EntityRole.TRIGGER_TOUCH),
    ("light", EntityRole.LIGHT),
    ("func_", EntityRole.BRUSH_MODEL),
    ("misc_", EntityRole.STATIC_MODEL),
    ("weapon_", EntityRole.WEAPON_SPAWN),
    ("script_", EntityRole.SCRIPT_ANCHOR),
    ("info_", EntityRole.SCRIPT_ANCHOR),
)


def classify_entity(classname: str, keys: dict[str, str] | None = None) -> EntityRole:
    """
    Map a source classname onto a role.

    Keys are consulted where the classname alone is ambiguous -- an
    `actor_*` with a `spawner` key is a spawner, not a placed AI.
    """
    cn = (classname or "").strip().lower()
    keys = keys or {}

    if cn in CLASSNAME_ROLES:
        role = CLASSNAME_ROLES[cn]
    else:
        role = EntityRole.UNKNOWN
        for prefix, r in _ROLE_PREFIXES:
            if cn.startswith(prefix):
                role = r
                break

    if role is EntityRole.AI_ACTOR:
        # Treyarch marks spawners with spawnflags bit 1 or an explicit key.
        if keys.get("spawner") or "spawner" in cn:
            return EntityRole.ENEMY_SPAWNER
        if "zombie" in cn or "dog" in cn:
            return EntityRole.ENEMY_SPAWNER
    return role


@dataclass(slots=True)
class CodirEntity:
    """
    One entity block.

    `keys` keeps the complete original key/value set. The converter reads from
    it, writes a translated copy, and the differential report diffs the two --
    so nothing is lost even when a key has no BO2 meaning.
    """

    index: int = 0
    classname: str = ""
    role: EntityRole = EntityRole.UNKNOWN
    transform: Transform = field(default_factory=Transform)
    keys: dict[str, str] = field(default_factory=dict)

    # ---- convenience accessors used all over the converters --------------

    @property
    def targetname(self) -> str:
        return self.keys.get("targetname", "")

    @property
    def target(self) -> str:
        return self.keys.get("target", "")

    @property
    def model(self) -> str:
        return self.keys.get("model", "")

    @property
    def is_brush_model(self) -> bool:
        """`"model" "*17"` means brush model 17 inside the BSP, not an xmodel."""
        return self.model.startswith("*")

    @property
    def brush_index(self) -> int | None:
        if not self.is_brush_model:
            return None
        try:
            return int(self.model[1:])
        except ValueError:
            return None

    @property
    def spawnflags(self) -> int:
        try:
            return int(self.keys.get("spawnflags", "0"))
        except ValueError:
            return 0

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self.keys[key])
        except (KeyError, ValueError):
            return default

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "classname": self.classname,
            "role": str(self.role),
            "transform": self.transform.to_dict(),
            "keys": self.keys,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "CodirEntity":
        return cls(
            index=d.get("index", 0),
            classname=d.get("classname", ""),
            role=EntityRole(d.get("role", "unknown")),
            transform=Transform.from_dict(d.get("transform")),
            keys=dict(d.get("keys") or {}),
        )

    def render(self) -> str:
        """Back to Radiant key/value syntax."""
        lines = ["{"]
        for k, v in self.keys.items():
            lines.append(f'"{k}" "{v}"')
        lines.append("}")
        return "\n".join(lines)


_BLOCK_RE = re.compile(r"\{(.*?)\}", re.DOTALL)
_KV_RE = re.compile(r'"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')


def parse_mapents(text: str) -> list[CodirEntity]:
    """
    Parse a `.d3dbsp.ents` / mapents payload.

    The format is identical from IW3 through T6, which is the one genuinely
    portable thing about map entities and the reason entity conversion is the
    highest-confidence stage in the whole pipeline.
    """
    entities: list[CodirEntity] = []
    for i, block in enumerate(_BLOCK_RE.findall(text)):
        keys: dict[str, str] = {}
        for key, value in _KV_RE.findall(block):
            keys[key.strip()] = value
        if not keys:
            continue
        classname = keys.get("classname", "")
        ent = CodirEntity(
            index=i,
            classname=classname,
            role=classify_entity(classname, keys),
            transform=Transform(
                origin=Vec3.parse(keys.get("origin")),
                angles=Vec3.parse(keys.get("angles")),
                scale=Vec3.parse(keys.get("modelscale")) if keys.get("modelscale") else Vec3(1, 1, 1),
            ),
            keys=keys,
        )
        # "modelscale" is a single float in every COD dialect, not a vector.
        if scale := keys.get("modelscale"):
            try:
                s = float(scale)
                ent.transform.scale = Vec3(s, s, s)
            except ValueError:
                pass
        entities.append(ent)
    return entities


@dataclass
class CodirEntityList(CodirAsset):
    """The map's whole entity set."""

    kind: str = "entities"
    entities: list[CodirEntity] = field(default_factory=list)

    def __iter__(self) -> Iterator[CodirEntity]:
        return iter(self.entities)

    def __len__(self) -> int:
        return len(self.entities)

    # ---- queries ---------------------------------------------------------

    def by_role(self, role: EntityRole) -> list[CodirEntity]:
        return [e for e in self.entities if e.role is role]

    def by_classname(self, classname: str) -> list[CodirEntity]:
        return [e for e in self.entities if e.classname == classname]

    def worldspawn(self) -> CodirEntity | None:
        found = self.by_role(EntityRole.WORLDSPAWN)
        return found[0] if found else None

    def role_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for e in self.entities:
            out[str(e.role)] = out.get(str(e.role), 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def classname_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for e in self.entities:
            out[e.classname] = out.get(e.classname, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def referenced_models(self) -> set[str]:
        """xmodels the entity list needs. Brush models are excluded."""
        return {e.model for e in self.entities if e.model and not e.is_brush_model}

    def has_player_spawn(self) -> bool:
        return bool(self.by_role(EntityRole.PLAYER_SPAWN) or self.by_role(EntityRole.TEAM_SPAWN))

    def to_dict(self) -> dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "count": len(self.entities),
                "role_counts": self.role_counts(),
                "classname_counts": self.classname_counts(),
                "entities": [e.to_dict() for e in self.entities],
            }
        )
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CodirEntityList":
        el = cls()
        el.load_base(d)
        el.entities = [CodirEntity.from_dict(e) for e in d.get("entities", [])]
        return el

    def render(self) -> str:
        return "\n".join(e.render() for e in self.entities) + "\n"
