"""
The source map's breakable props (dynEnts), as script models Black Ops II scripts break.

Black Ops keeps a map's crates, paper stacks and electrical-box lids in its clipmap's dynEnt list:
props the engine itself breaks (a crate shatters into its destroyFx at 0 health) or knocks loose (a
lid flies off on its hinge). The world linker builds no dynEnts, so on zombie_coast (v163) the
crates on the ship by Mule Kick were missing and "destroyables are unbreakable".

Each real dynEnt (Black Ops pads the list with empty slots whose model is `$missing`) becomes a
`script_model` named `codport_dynent` before the dependency graph is built, so its model, collision
and effect travel like any placed model's. `DYNENT_SERVER` (appended to a Black Ops zombies map's
server script by the zombies adapter) gives each one its health and breaks it:

- `script_int`: health (Black Ops' 0 is "breaks at any hit": 1);
- `script_string`: the destroy effect, played where it broke;
- `script_noteworthy`: "launch" for a hinged lid (Black Ops' type 1): knocked loose as a physics
  object; otherwise the prop shatters and is removed.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from codport.codir.entity import CodirEntity, parse_mapents

TARGETNAME = "codport_dynent"
#: Black Ops' DYNENT_TYPE_HINGE: the prop is knocked loose rather than destroyed.
HINGE = 1


@dataclass(frozen=True)
class Dynent:
    model: str
    origin: tuple[float, float, float]
    angles: tuple[float, float, float]
    health: int
    destroy_fx: str
    hinge: bool


def quat_to_angles(x: float, y: float, z: float, w: float) -> tuple[float, float, float]:
    """A unit quaternion as Call of Duty angles (pitch, yaw, roll), in degrees."""
    norm = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / norm, y / norm, z / norm, w / norm
    forward = (1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y))
    left = (2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x))
    up = (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y))
    pitch = -math.degrees(math.asin(max(-1.0, min(1.0, forward[2]))))
    yaw = math.degrees(math.atan2(forward[1], forward[0]))
    roll = math.degrees(math.atan2(left[2], up[2]))
    return pitch, yaw, roll


def source_dynents(extracted: Path) -> list[Dynent]:
    """The real dynEnts of every clipmap in the extracted world packages."""
    out: list[Dynent] = []
    for path in sorted(Path(extracted).glob("worldpkg/*/clipmap.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        models = data.get("models") or []
        for lst in data.get("dynEntDefLists") or []:
            for d in lst or []:
                index = d.get("xmodel")
                if not isinstance(index, int) or not 0 <= index < len(models):
                    continue
                model = str(models[index] or "")
                if not model or model.startswith("$"):
                    continue
                origin = d.get("origin") or [0, 0, 0]
                quat = d.get("quat") or [0, 0, 0, 1]
                try:
                    o = (float(origin[0]), float(origin[1]), float(origin[2]))
                    a = quat_to_angles(*(float(q) for q in quat[:4]))
                except (TypeError, ValueError, IndexError):
                    continue
                out.append(Dynent(model, o, a, max(1, int(d.get("health") or 0)),
                                  str(d.get("destroyFx") or ""), int(d.get("type") or 0) == HINGE))
    return out


def dynent_entities(dynents: list[Dynent], first_index: int = 0) -> list[CodirEntity]:
    """The dynEnts as `codport_dynent` script models."""
    blocks = []
    for d in dynents:
        keys = {
            "classname": "script_model",
            "targetname": TARGETNAME,
            "model": d.model,
            "origin": " ".join(f"{v:.3f}" for v in d.origin),
            "angles": " ".join(f"{v:.3f}" for v in d.angles),
            "script_int": str(d.health),
            "script_noteworthy": "launch" if d.hinge else "destroy",
        }
        if d.destroy_fx:
            keys["script_string"] = d.destroy_fx
        blocks.append("{\n" + "\n".join(f'"{k}" "{v}"' for k, v in keys.items()) + "\n}")
    entities = parse_mapents("\n".join(blocks))
    for i, e in enumerate(entities):
        e.index = first_index + i
    return entities


def dynent_effects(dynents: list[Dynent]) -> set[str]:
    return {d.destroy_fx for d in dynents if d.destroy_fx}


DYNENT_SERVER = r"""
// codport: the source map's breakable props (codport/convert/dynents.py). Black Ops' engine broke its
// dynEnts; Black Ops II's world has none, so they are script models broken here: health from
// script_int, the destroy effect from script_string, a hinged lid knocked loose ("launch").
codport_dynents()
{
	props = GetEntArray( "codport_dynent", "targetname" );
	for ( i = 0; i < props.size; i++ )
	{
		if ( IsDefined( props[i].script_string ) && props[i].script_string != "" )
		{
			if ( !IsDefined( level._effect[ props[i].script_string ] ) )
			{
				level._effect[ props[i].script_string ] = loadfx( props[i].script_string );
			}
		}
		props[i] thread codport_dynent_think();
	}
}

codport_dynent_think()
{
	self endon( "death" );
	health = 1;
	if ( IsDefined( self.script_int ) && self.script_int > 0 )
	{
		health = self.script_int;
	}
	// The engine's own health stays high (a script model starts at 0, already "dead" to the damage code);
	// Black Ops' health is counted here.
	self.health = 1000000;
	self SetCanDamage( 1 );
	while ( 1 )
	{
		self waittill( "damage", amount, attacker, direction, point );
		self.health = 1000000;
		health = health - amount;
		if ( health > 0 )
		{
			continue;
		}
		if ( IsDefined( self.script_string ) && IsDefined( level._effect[ self.script_string ] ) )
		{
			PlayFX( level._effect[ self.script_string ], self.origin, AnglesToForward( self.angles ), AnglesToUp( self.angles ) );
		}
		self SetCanDamage( 0 );
		if ( IsDefined( self.script_noteworthy ) && self.script_noteworthy == "launch" )
		{
			if ( !IsDefined( direction ) )
			{
				direction = AnglesToForward( self.angles );
			}
			if ( !IsDefined( point ) )
			{
				point = self.origin;
			}
			self PhysicsLaunch( point, VectorNormalize( direction ) * 40 );
			return;
		}
		self Delete();
		return;
	}
}
"""
