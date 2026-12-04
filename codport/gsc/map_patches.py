"""
Documented fixes for particular maps, where the cause is the map's own logic.

Most of what a port needs follows from the two games' rules and is done generically. A few
things follow only from one map's own scripts: Call of the Dead holds every zombie until George
Romero has emerged, and George is Black Ops' director AI, which is not ported -- so that map
spawns nothing unless the wait is lifted. No general rule can infer that. Each fix here is an
exact text anchor in codport's own translation, the replacement, and the measured reason; an
anchor that is not found is reported, never guessed at.

zombie_coast's fixes were each made and measured on the hand-built port first (2026-09-17/19):
the director wait (no zombie ever spawned), the flinger (its init waits for spawning and blocked
the init that enables spawning), the client frost callback (the client VM ran out of variables
36 seconds in), and the ziplines (Black Ops' own ride used a vehicle Black Ops II has no
equivalent of here; re-done on a script_model moved along the line's own node chain).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable

from codport.bo2 import character_exerts as _character_exerts
from codport.codir.common import Transform, Vec3
from codport.codir.entity import CodirEntity, EntityRole
from codport.gsc.director import GEORGE_CLIENT, GEORGE_LIGHT_ANCHOR, GEORGE_LIGHT_REGISTER, GEORGE_SERVER

MARKER = "codport_map_patch"

#: The MAP_PATCHES key whose fixes apply to every map (Black Ops' shared weapon scripts).
ALL_MAPS = "*"

#: `<rider>.fake_weapon LinkTo(<rider>, "tag_weapon_right");` in a client script whose `self` is the player.
FAKE_WEAPON_LINK = (r'(?m)^([ \t]*)([\w.\[\]]+)\.fake_weapon[ \t]+LinkTo\(\s*\2\s*,\s*"tag_weapon_right"\s*\);'
                    r'[ \t]*(?=\r?$)')
FAKE_WEAPON_ATTACH = ("\\g<0>\n"
                      "\\1if ( self.weapon != \"none\" )\n"
                      "\\1{\n"
                      "\\1\t\\2 attach( getweaponmodel( self.weapon ), \"tag_weapon_right\" );\n"
                      "\\1\t\\2 useweaponhidetags( self.weapon );\n"
                      "\\1\t\\2.fake_weapon hide();\n"
                      "\\1}")

#: `<var> = spawn( "trigger_radius_use", ... );` on a line of its own: group 1 the indent, 2 the variable.
SPAWNED_USE_TRIGGER = (r'(?mi)^([ \t]*)([\w.]+(?:\[[^\]\n]*\])?)[ \t]*=[ \t]*spawn[ \t]*\([ \t]*"trigger_radius_use"'
                       r'[^;\n]*\);[ \t]*(?=\r?$)')


@dataclass(frozen=True)
class TextPatch:
    script: str
    anchor: str
    replacement: str
    why: str


@dataclass(frozen=True)
class AppendPatch:
    script: str
    text: str
    why: str


@dataclass(frozen=True)
class RegexPatch:
    """A rewrite applied to every script of the map (or of every map, under ALL_MAPS)."""
    pattern: str
    replacement: str
    why: str


@dataclass
class MapPatchSet:
    scripts: list[TextPatch | AppendPatch] = field(default_factory=list)
    rewrites: list[RegexPatch] = field(default_factory=list)
    entities: list[Callable[[list[CodirEntity]], tuple[list[CodirEntity], str]]] = field(default_factory=list)


@dataclass
class PatchResult:
    text: str
    applied: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def apply_script_patches(map_name: str, script: str, text: str) -> PatchResult:
    """Every patch for this map and script, in order. Idempotent: a patched text is left as is."""
    result = PatchResult(text=text)
    # "*" holds fixes to the source game's shared scripts, for every map that carries them.
    patches = [p for key in (ALL_MAPS, map_name) for p in MAP_PATCHES.get(key, MapPatchSet()).scripts
               if p.script == script]
    rewrites = [r for key in (ALL_MAPS, map_name) for r in MAP_PATCHES.get(key, MapPatchSet()).rewrites]
    work = text.replace("\r\n", "\n")
    if MARKER in text or not (patches or any(re.search(r.pattern, work) for r in rewrites)):
        return result
    for rewrite in rewrites:
        work, count = re.subn(rewrite.pattern, rewrite.replacement, work)
        if count:
            result.applied.append(f"{rewrite.why} (x{count})")
    for patch in patches:
        if isinstance(patch, AppendPatch):
            work = work.rstrip("\n") + "\n\n" + patch.text.strip("\n") + "\n"
            result.applied.append(patch.why)
            continue
        if work.count(patch.anchor) != 1:
            result.missing.append(patch.why)
            continue
        work = work.replace(patch.anchor, patch.replacement)
        result.applied.append(patch.why)
    if result.applied:
        work = f"// {MARKER}: {map_name} (see codport/gsc/map_patches.py)\n" + work
    result.text = work
    return result


#: Entities a map's script spawns at run time (as Black Ops' own did), shown to the build's planners so
#: what they need ships -- but never written into the world: the world linker cannot take a trigger
#: without a brush (zombie_coast v106: Mule Kick's trigger_radius_use crashed the link, 0xC0000409).
def patch_effects(map_name: str) -> set[str]:
    """
    Effects the map's script patches load (`loadfx( "..." )` in their text). The patches are applied to the
    translated scripts, after the shared-effects merge has read the dump's own, so their effects are named here.
    """
    import re as _re

    found: set[str] = set()
    for patch in MAP_PATCHES.get(map_name, MapPatchSet()).scripts:
        text = patch.text if isinstance(patch, AppendPatch) else patch.replacement
        found.update(m.replace("\\", "/") for m in _re.findall(r'\bloadfx\s*\(\s*"([^"]+)"', text, _re.I))
    return found


def script_spawned_entities(map_name: str) -> list[CodirEntity]:
    if map_name == "zombie_coast":
        return coast_mule_kick([])[0]
    return []


#: Perk machine models Black Ops II looks up under another targetname than Black Ops. Its turn_deadshot_on
#: finds the machine as `vending_deadshot_model` (the name its own spawned machines get, _zm_perks); Black
#: Ops' (Call of the Dead) is `vending_deadshot`, so the port's machine never took its lit model or its
#: light when the power came on ("Deadshot has no yellow lighting"). The trigger is found by its target,
#: which stays `vending_deadshot`. Every other perk machine has the same name in both games.
PERK_MACHINE_TARGETNAMES = {"vending_deadshot": "vending_deadshot_model"}


def perk_machine_targetnames(entities: list[CodirEntity]) -> tuple[list[CodirEntity], str]:
    renamed = 0
    for entity in entities:
        new = PERK_MACHINE_TARGETNAMES.get(entity.targetname or "")
        if new and entity.classname == "script_model":
            entity.keys["targetname"] = new
            renamed += 1
    return entities, f"{renamed} perk machine model(s) given Black Ops II's targetname" if renamed else ""


#: Entity patches every map takes, before its own.
GENERIC_ENTITY_PATCHES = (perk_machine_targetnames,)


def apply_entity_patches(map_name: str, entities: list[CodirEntity]) -> tuple[list[CodirEntity], list[str]]:
    notes: list[str] = []
    for patch in (*GENERIC_ENTITY_PATCHES, *MAP_PATCHES.get(map_name, MapPatchSet()).entities):
        entities, note = patch(entities)
        if note:
            notes.append(note)
    return entities, notes


# ---------------------------------------------------------------------------
# zombie_coast
# ---------------------------------------------------------------------------

#: Black Ops vehicle node speeds are mph; a node's speed applies from it onward.
MPH_TO_UNITS = 17.6


#: Black Ops' client-only script models (spawnflags 2) Coast's client script animates or lights: through v165 the
#: lifeboats and crane hooks hung still and the flares never burned, however the client code was fixed. They are
#: made server entities under names of their own, run by _COAST_SERVER_PROPS.
COAST_CLIENT_PROPS = {"coast_flare": "codport_flare", "fxanim": "codport_fxanim"}


def coast_server_props(entities: list[CodirEntity]) -> tuple[list[CodirEntity], str]:
    moved = 0
    for e in entities:
        new = COAST_CLIENT_PROPS.get(e.targetname)
        if new is None or e.classname != "script_model":
            continue
        e.keys.pop("spawnflags", None)
        e.keys["targetname"] = new
        moved += 1
    return entities, f"{moved} client-only props (flares, lifeboats, crane hooks) run by the server"


_COAST_ENVIRONMENTAL = "maps/mp/zombie_coast_environmental.gsc"
_COAST_SERVER_PROPS = r"""
// codport: Black Ops' client-only flares and fxanim props, run by the server (map_patches.COAST_CLIENT_PROPS).
// The flares burn on tag_fx (script_int 1: the effect without its dynamic light), the lifeboats and crane hooks
// loop their fxanim from a random start, as the client script's flare_effects and fxanim_think did.
#using_animtree("fxanim_props_dlc3");

codport_server_props()
{
	// Black Ops II refuses an animtree on script models it was not told about at load ("Unrecognized animtree
	// 'fxanim_props_dlc3'. You may need to call ScriptModelsUseAnimTree()", v167).
	ScriptModelsUseAnimTree( #animtree );
	level._effect["codport_flare"] = loadfx( "maps/zombie/fx_zmb_coast_flare" );
	level._effect["codport_flare_no_dlight"] = loadfx( "maps/zombie/fx_zmb_coast_flare_no_dlight" );
	level thread codport_server_props_start();
}

codport_server_props_start()
{
	wait 1;
	flares = GetEntArray( "codport_flare", "targetname" );
	for ( i = 0; i < flares.size; i++ )
	{
		effect = "codport_flare";
		if ( IsDefined( flares[i].script_int ) && flares[i].script_int == 1 )
		{
			effect = "codport_flare_no_dlight";
		}
		PlayFXOnTag( level._effect[ effect ], flares[i], "tag_fx" );
	}
	props = GetEntArray( "codport_fxanim", "targetname" );
	for ( i = 0; i < props.size; i++ )
	{
		props[i] thread codport_fxanim_prop();
	}
}

codport_fxanim_prop()
{
	self endon( "death" );
	anims = [];
	anims["hook_anim"] = %fxanim_zom_ship_crane01_hook_anim;
	anims["boat_anim"] = %fxanim_zom_ship_lifeboat_anim;
	if ( !IsDefined( self.script_noteworthy ) || !IsDefined( anims[ self.script_noteworthy ] ) )
	{
		return;
	}
	a = anims[ self.script_noteworthy ];
	wait RandomFloatRange( 1, 2 );
	// codport_debug_props 1: what each prop plays, to tell a missing animation from one that never moves.
	if ( GetDvarInt( "codport_debug_props" ) )
	{
		IPrintLn( "codport prop " + self.script_noteworthy + " " + self.model + " anim length " + GetAnimLength( a ) + " at " + self.origin );
	}
	self UseAnimTree( #animtree );
	for ( ;; )
	{
		self ClearAnim( a, 0 );
		self SetAnim( a, 1, 0, 1 );
		wait GetAnimLength( a );
	}
}
"""


def coast_zipline_paths(entities: list[CodirEntity]) -> tuple[list[CodirEntity], str]:
    """
    Bake each `player_zipline` line's vehicle-node chain into ordered path structs.

    `<trigger target>_codport_path` structs: `script_int` is the order, `script_noteworthy` the
    travel time in ms from the previous node at Black Ops' own node speeds.
    """
    kept = [e for e in entities if not e.targetname.endswith("_codport_path")]
    nodes = {e.targetname: e for e in kept if e.classname.startswith("info_vehicle_node") and e.targetname}
    added: list[CodirEntity] = []
    lines = 0
    for trig in [e for e in kept if e.targetname == "player_zipline" and e.target]:
        chain: list[CodirEntity] = []
        cur, seen = trig.target, set()
        while cur in nodes and cur not in seen:
            seen.add(cur)
            chain.append(nodes[cur])
            cur = nodes[cur].target
        if len(chain) < 2:
            continue
        speed = float(chain[0].keys.get("speed") or 25)
        for i, node in enumerate(chain):
            ms = 0
            if i:
                a, b = chain[i - 1].transform.origin, node.transform.origin
                ms = int(round(math.dist((a.x, a.y, a.z), (b.x, b.y, b.z)) / (speed * MPH_TO_UNITS) * 1000))
            if node.keys.get("speed"):
                speed = float(node.keys["speed"])
            o = node.transform.origin
            added.append(CodirEntity(
                classname="script_struct", role=EntityRole.SCRIPT_ANCHOR,
                transform=Transform(origin=Vec3(o.x, o.y, o.z), angles=Vec3()),
                keys={"classname": "script_struct", "targetname": f"{trig.target}_codport_path",
                      "script_int": str(i), "script_noteworthy": str(ms)},
            ))
        lines += 1
    return kept + added, f"{lines} zipline path(s) baked from their vehicle nodes" if lines else ""


#: Black Ops' Mule Kick on Call of the Dead, from its update (common_zombie_patch: _zombiemode_ffotd
#: turns it on with scr_zm_extra_perk_coast, which the retail game set; _zombiemode places it):
#: the machine on the ship at (2424.4, -2884.3, 314) facing 231.6, its trigger 30 up, radius 20,
#: height 70. The map itself has no entity for it, so the port had no Mule Kick (v104).
COAST_MULE_KICK = {"origin": (2424.4, -2884.3, 314.0), "yaw": 231.6}


def coast_mule_kick(entities: list[CodirEntity]) -> tuple[list[CodirEntity], str]:
    """Add Black Ops' patch-placed Mule Kick machine and its vending trigger, once."""
    if any(e.targetname == "vending_additionalprimaryweapon" for e in entities):
        return entities, ""
    x, y, z = COAST_MULE_KICK["origin"]
    machine = CodirEntity(
        classname="script_model", role=EntityRole.SCRIPT_ANCHOR,
        transform=Transform(origin=Vec3(x, y, z), angles=Vec3(0, COAST_MULE_KICK["yaw"], 0)),
        keys={"classname": "script_model", "targetname": "vending_additionalprimaryweapon",
              "model": "zombie_vending_three_gun", "origin": f"{x} {y} {z}",
              "angles": f"0 {COAST_MULE_KICK['yaw']} 0"},
    )
    trigger = CodirEntity(
        classname="trigger_radius_use", role=EntityRole.SCRIPT_ANCHOR,
        transform=Transform(origin=Vec3(x, y, z + 30), angles=Vec3()),
        keys={"classname": "trigger_radius_use", "targetname": "zombie_vending",
              "target": "vending_additionalprimaryweapon", "script_noteworthy": "specialty_additionalprimaryweapon",
              "origin": f"{x} {y} {z + 30}", "radius": "40", "height": "70",
              "script_sound": "mus_perks_mulekick_jingle", "script_label": "mus_perks_mulekick_sting"},
    )
    return entities + [machine, trigger], "Mule Kick placed where Black Ops' update puts it"


_COAST_WATER = "maps/mp/zombie_coast_water.gsc"

#: Black Ops freezes and shatters a zombie the water kills: zombie_coast_water's water_damage_zombie() kills it
#: with `self.water_damage` set, and common_zombie's freezegun script (`is_freezegun_damage` returns true for
#: it) gives it the frost and the shatter. Call of the Dead has no freezegun, so that script is never carried
#: and the water's kills fell over like any other ("supposed to freeze and explode"). Black Ops II's death
#: callback (_zm_spawner::register_zombie_death_animscript_callback) adds it back; returning false keeps the
#: stock death (points, powerups) and gives it Black Ops' freeze death: a frozen pose that holds until it is shot
#: (shatter), bumped by another zombie or the pose ends (crumple) -- v172 shattered every one after a second
#: ("should get put in a block of ice and shouldn't explode until you shoot them").
#: Black Ops' zombie_water_out / zombie_water_in test IsTouching against the sea's damage volumes. Black Ops II's
#: actors are taller boxes (George 96 units, the port's own), and a zombie on the floor just above a volume's top
#: touched it, took the water's slow and its freeze kill, at the lighthouse's foot above all (tester list: "zombies
#: sometimes freeze at the bottom of the lighthouse because the area incorrectly registers as water", in the way of
#: the V-R11 step of the egg). Touching counts only when a point 12 units above its feet is inside too.
COAST_WATER_FEET = """
// codport: in the sea only with its feet in it (codport/gsc/map_patches.py).
codport_touching_water( trigger )
{
	if ( !self isTouching( trigger ) )
		return false;
	if ( !isdefined( level.codport_water_probe ) )
		level.codport_water_probe = spawn( "script_origin", self.origin );
	level.codport_water_probe.origin = self.origin + ( 0, 0, 12 );
	return level.codport_water_probe isTouching( trigger );
}
"""

COAST_WATER_FREEZE_INIT = "\tlevel thread check_water();\n"
COAST_WATER_FREEZE_INIT_PATCHED = (
    "\t// codport: the water's frozen kills shatter as in Black Ops (codport/gsc/map_patches.py).\n"
    "\tcodport_water_freeze_init();\n"
    "\tlevel thread codport_water_players();\n"
    "\tlevel thread check_water();\n"
)
COAST_WATER_FREEZE = r"""
codport_water_freeze_init()
{
	level._effect["freezegun_shatter"] = loadfx( "weapon/freeze_gun/fx_freezegun_shatter" );
	level._effect["freezegun_crumple"] = loadfx( "weapon/freeze_gun/fx_freezegun_crumple" );
	level._effect["freezegun_damage_torso"] = loadfx( "maps/zombie/fx_zombie_freeze_torso" );
	level._effect["freezegun_damage_sm"] = loadfx( "maps/zombie/fx_zombie_freeze_md" );
	maps\mp\zombies\_zm_spawner::register_zombie_death_animscript_callback( ::codport_water_freeze_death );
}

codport_water_freeze_death()
{
	if ( !( isdefined( self.water_damage ) && self.water_damage ) )
		return false;
	if ( isdefined( self.isdog ) && self.isdog )
		return false;
	if ( !( isdefined( self.has_legs ) && self.has_legs ) )
	{
		// No crawling freeze state on Black Ops II's tree: a legless zombie shatters at once.
		self thread codport_water_freeze_shatter();
		return false;
	}
	// Black Ops' freezegun_death(): one of the freeze deaths, no ragdoll, frozen in place until shot
	// (shatter), bumped by another zombie (crumple) or the pose ends (crumple).
	states = [];
	states[0] = "codport_ai_zombie_freeze_death_a";
	states[1] = "codport_ai_zombie_freeze_death_b";
	states[2] = "codport_ai_zombie_freeze_death_c";
	states[3] = "codport_ai_zombie_freeze_death_d";
	states[4] = "codport_ai_zombie_freeze_death_e";
	self.deathanim = states[ randomint( states.size ) ];
	self.deathanim_substate = undefined;
	self.skip_death_notetracks = 1;
	self.nodeathragdoll = 1;
	self thread codport_water_frozen();
	return false;
}

codport_water_frozen()
{
	playfxontag( level._effect["freezegun_damage_torso"], self, "j_spinelower" );
	playfxontag( level._effect["freezegun_damage_sm"], self, "j_head" );
	playfxontag( level._effect["freezegun_damage_sm"], self, "j_wrist_le" );
	playfxontag( level._effect["freezegun_damage_sm"], self, "j_wrist_ri" );
	// The same block of ice a frozen player stands in, until the zombie shatters or crumbles.
	block = spawn( "script_model", self.origin );
	block setmodel( "p_zom_freeze_effect_ice" );
	block.angles = ( 0, self.angles[1], 0 );
	self.codport_ice_block = block;
	block thread codport_water_ice_expire();
	shatter = spawn( "trigger_damage", self.origin, 0, 15, 72 );
	shatter enablelinkto();
	shatter linkto( self );
	// SF_TOUCH_AI_AXIS | SF_TOUCH_AI_ALLIES | SF_TOUCH_AI_NEUTRAL | SF_TOUCH_VEHICLE | SF_TOUCH_ONCE
	crumple = spawn( "trigger_radius", self.origin, 1 + 2 + 4 + 16 + 64, 15, 72 );
	crumple enablelinkto();
	crumple linkto( self );
	self thread codport_water_frozen_wait( shatter, "damage", "freezegun_shatter", shatter, crumple );
	self thread codport_water_frozen_wait( crumple, "trigger", "freezegun_crumple", shatter, crumple );
	self endon( "codport_unfrozen" );
	wait 0.05;
	pose = 4.0;
	if ( isdefined( self ) )
		pose = self getanimlengthfromasd();
	wait pose;
	self thread codport_water_unfreeze( "freezegun_crumple", shatter, crumple );
}

codport_water_ice_expire()
{
	// A body the game removes before it shatters must not leave its ice standing.
	wait 30;
	if ( isdefined( self ) )
		self delete();
}

codport_water_frozen_wait( trigger, event, fx, shatter, crumple )
{
	self endon( "codport_unfrozen" );
	trigger waittill( event );
	self thread codport_water_unfreeze( fx, shatter, crumple );
}

codport_water_unfreeze( fx, shatter, crumple )
{
	if ( !isdefined( self ) || ( isdefined( self.codport_unfrozen ) && self.codport_unfrozen ) )
		return;
	self.codport_unfrozen = 1;
	self notify( "codport_unfrozen" );
	if ( isdefined( shatter ) )
		shatter delete();
	if ( isdefined( crumple ) )
		crumple delete();
	if ( isdefined( self.codport_ice_block ) )
		self.codport_ice_block delete();
	playfx( level._effect[fx], self.origin );
	playsoundatposition( "wpn_freezegun_shatter_zombie", self.origin );
	self hide();
}

// Black Ops' water as the player feels it. Black Ops' engine splashed a bullet on the sea and let a wading player
// slide on with their own momentum; Black Ops II does neither for the port's sea (zom_ocean_water_dynamic, one plane
// at height 0, flagged no-impact). Both are scripted here: the shot's crossing of the sea plays the water hit, and in
// the water a share of the player's own motion carries on ("slip you around a bit like a current").
codport_water_players()
{
	level._effect["codport_water_hit"] = loadfx( "impacts/fx_small_waterhit" );
	for ( ;; )
	{
		level waittill( "connected", player );
		player thread codport_on_spawn_water_splash();
		player thread codport_on_spawn_water_current();
	}
}

codport_on_spawn_water_splash()
{
	self endon( "disconnect" );
	self notify( "codport_water_splash" );
	self endon( "codport_water_splash" );
	// A build loads Black Ops' water hit (codport_water_players); a hot-patch onto a build without it uses the
	// risers' water burst, which every build carries.
	if ( !isdefined( level._effect["codport_water_hit"] ) )
		level._effect["codport_water_hit"] = loadfx( "maps/zombie/fx_mp_zombie_hand_water_burst" );
	for ( ;; )
	{
		self waittill( "weapon_fired" );
		eye = self geteye();
		end = eye + anglestoforward( self getplayerangles() ) * 8000;
		trace = bullettrace( eye, end, 1, self );
		hit = trace["position"];
		// The sea is the plane z = 0 (zombie_coast's ocean collision); a shot that crosses it splashes there. The
		// trace usually stops on that collision, at z ~ 0 rather than under it, which the crossing test skipped:
		// a shot on the sea never splashed (v178 testers). A hit on the surface itself, by height or by its
		// surface type, splashes too.
		if ( eye[2] <= 0 )
			continue;
		on_water = isdefined( trace["surfacetype"] ) && trace["surfacetype"] == "water";
		if ( hit[2] > 2 && !on_water )
			continue;
		spot = hit;
		if ( hit[2] < 0 )
		{
			t = eye[2] / ( eye[2] - hit[2] );
			spot = eye + ( hit - eye ) * t;
		}
		playfx( level._effect["codport_water_hit"], ( spot[0], spot[1], 0 ), ( 0, 0, 1 ) );
	}
}

codport_on_spawn_water_current()
{
	self endon( "disconnect" );
	self notify( "codport_water_current" );
	self endon( "codport_water_current" );
	// The water carries the player the way they move (the user, v174: "if you walk forward it'll flow you
	// forward, right ... right"): a fixed push along their own motion, not a share of it -- a share compounded
	// every server frame into a shove that made crossing near impossible (v173 hot-patch). It eases off over
	// about half a second once they stop.
	carry = ( 0, 0, 0 );
	for ( ;; )
	{
		wait 0.05;
		if ( !isdefined( level.water ) || !isalive( self ) || self.sessionstate != "playing"
			|| ( isdefined( self.codport_iced ) && self.codport_iced ) )
		{
			continue;
		}
		in_water = 0;
		for ( i = 0; i < level.water.size; i++ )
		{
			if ( self istouching( level.water[i] ) )
			{
				in_water = 1;
				break;
			}
		}
		if ( !in_water || !self isonground() )
		{
			continue;
		}
		v = self getvelocity();
		flat = ( v[0], v[1], 0 );
		if ( length( flat ) > 20 )
			carry = vectornormalize( flat ) * 45;
		else
			carry = carry * 0.85;
		if ( length( carry ) < 3 )
			continue;
		self setvelocity( v + carry );
	}
}

codport_water_freeze_shatter()
{
	playfxontag( level._effect["freezegun_damage_torso"], self, "j_spinelower" );
	playfxontag( level._effect["freezegun_damage_sm"], self, "j_head" );
	wait 1.0;
	if ( !isdefined( self ) )
		return;
	origin = self.origin;
	playfx( level._effect["freezegun_shatter"], origin );
	playsoundatposition( "wpn_freezegun_shatter_zombie", origin );
	self hide();
}
"""

_COAST_SERVER = "maps/mp/zombie_coast.gsc"
_COAST_CLIENT = "clientscripts/mp/zombie_coast.csc"

_COAST_MULE_KICK = r"""
codport_place_mule_kick()
{
	// codport: Black Ops' update placed Mule Kick from script (place_additionalprimaryweapon_machine);
	// spawned here before Black Ops II's perk init collects the vending triggers. A world trigger
	// without a brush crashes the world linker, so it is not baked into the map (v106).
	if ( isdefined( getent( "vending_additionalprimaryweapon", "targetname" ) ) )
		return;
	origin = ( 2424.4, -2884.3, 314 );
	machine = spawn( "script_model", origin );
	machine.angles = ( 0, 231.6, 0 );
	machine setmodel( "zombie_vending_three_gun" );
	machine.targetname = "vending_additionalprimaryweapon";
	// Black Ops II's own script-placed machines (_zm_perks::perk_machine_spawn_init): a 40-unit use
	// trigger -- Black Ops' 20 sits inside the machine, out of a player's reach -- usable by every team.
	// A spawned trigger has no team, and Black Ops II's use list skips it for every player until
	// triggerignoreteam (v160: "Mule Kick is not purchasable").
	trig = spawn( "trigger_radius_use", origin + ( 0, 0, 30 ), 0, 40, 70 );
	trig triggerignoreteam();
	trig.targetname = "zombie_vending";
	trig.target = "vending_additionalprimaryweapon";
	trig.script_noteworthy = "specialty_additionalprimaryweapon";
	trig.script_sound = "mus_perks_mulekick_jingle";
	trig.script_label = "mus_perks_mulekick_sting";
	// Its collision: Black Ops II's own perk machine box (zm_collision_perks1), spawned solid at the machine as
	// stock perk_machine_spawn_init spawns it for every machine. Black Ops' 64x64x256 clip box, hidden or solid,
	// stopped nothing in Black Ops II (v186/v187: "can still walk thru mule kick").
	precachemodel( "zm_collision_perks1" );
	level thread codport_mule_kick_collision();
}

codport_mule_kick_collision()
{
	// Waits for the machine: a hot-patch starts this before the map has placed it.
	machine = getent( "vending_additionalprimaryweapon", "targetname" );
	for ( i = 0; !isdefined( machine ) && i < 120; i++ )
	{
		wait 0.5;
		machine = getent( "vending_additionalprimaryweapon", "targetname" );
	}
	if ( !isdefined( machine ) || isdefined( level.codport_mule_kick_collision ) )
		return;
	collision = spawn( "script_model", machine.origin, 1 );
	collision.angles = machine.angles;
	collision setmodel( "zm_collision_perks1" );
	collision disconnectpaths();
	level.codport_mule_kick_collision = collision;
}

// The box draws from every gun in it with equal odds, as Black Ops II's own does, but keeps its last
// eight results for the back of the draw, so a player sees the rest of the box before a repeat
// (v108: "the box keeps giving the same like 6 items make it more fair"). Nothing leaves the box:
// when only recent guns can be given, one of them is.
codport_box_fair_order( keys )
{
	if ( !isdefined( level.codport_box_recent ) )
		level.codport_box_recent = [];
	front = [];
	back = [];
	for ( i = 0; i < keys.size; i++ )
	{
		if ( isinarray( level.codport_box_recent, keys[i] ) )
			back[back.size] = keys[i];
		else
			front[front.size] = keys[i];
	}
	for ( i = 0; i < back.size; i++ )
		front[front.size] = back[i];
	pap = getentarray( "specialty_weapupgrade", "script_noteworthy" );
	for ( i = 0; i < front.size; i++ )
	{
		if ( !maps\mp\zombies\_zm_magicbox::treasure_chest_canplayerreceiveweapon( self, front[i], pap ) )
			continue;
		recent = [];
		for ( j = 0; j < level.codport_box_recent.size; j++ )
		{
			if ( level.codport_box_recent[j] != front[i] && level.codport_box_recent.size - j <= 7 )
				recent[recent.size] = level.codport_box_recent[j];
		}
		recent[recent.size] = front[i];
		level.codport_box_recent = recent;
		break;
	}
	return front;
}

// Black Ops names each perk machine's clip brush after the machine (vending_revive, script_noteworthy
// "clip"). Black Ops II's power-off pass sets the machine's model on every entity of that name, so
// the brush grew a second machine 76 units up -- the "board" stuck through Quick Revive (v112).
// Each clip gets a name of its own and is handed to its trigger as `clip`, where Black Ops II's
// solo Quick Revive looks for the clip it removes.
codport_perk_clips()
{
	triggers = getentarray( "zombie_vending", "targetname" );
	for ( i = 0; i < triggers.size; i++ )
	{
		if ( !isdefined( triggers[i].target ) )
			continue;
		parts = getentarray( triggers[i].target, "targetname" );
		for ( j = 0; j < parts.size; j++ )
		{
			if ( parts[j].classname != "script_brushmodel" )
				continue;
			if ( !isdefined( parts[j].script_noteworthy ) || parts[j].script_noteworthy != "clip" )
				continue;
			parts[j].targetname = triggers[i].target + "_clip";
			triggers[i].clip = parts[j];
		}
	}
}

codport_bo1_movement()
{
	codport_perk_clips();
	level.customrandomweaponweights = ::codport_box_fair_order;
	// codport: Black Ops' zombies run on its single-player executable, whose slide on a slick surface
	// (the cave slide down to the sickle) wishes for 450 units/s; Black Ops II's default is 4000, so
	// the slide ran several times too fast. Friction (1.5) and the velocity cap (500) are the same.
	setdvar( "player_sliding_wishspeed", "450" );
}
"""

_COAST_ZIPLINES = r"""
codport_ziplines()
{
	// codport: Black Ops' maps/_zombiemode_player_zipline::main() rode a misc_freefall vehicle along
	// a vehicle spline; Black Ops II has neither here, so the ride is a script_model moved along the
	// line's own node chain (baked into <target>_codport_path structs). Gate, jump, ride and landing
	// follow Black Ops' script. Not ported: the third-person ride animation, rumble, the landing POI.
	// The rider is linked to a tag_origin model; precached here, before main() first waits.
	precachemodel( "tag_origin" );
	level thread codport_zipline_jump_watch();
	flag_wait( "initial_blackscreen_passed" );
	// Players who connected before the watcher started (the host) never sent it "connected".
	players = get_players();
	for ( i = 0; i < players.size; i++ )
		players[i] thread codport_player_jump_watch();
	trigs = getentarray( "player_zipline", "targetname" );
	for ( i = 0; i < trigs.size; i++ )
		trigs[i] thread codport_zipline_think();
}

codport_zipline_jump_watch()
{
	for ( ;; )
	{
		level waittill( "connected", player );
		player thread codport_player_jump_watch();
	}
}

codport_player_jump_watch()
{
	// Black Ops' jump_button_monitor: the time of the last jump press (Black Ops II has
	// jumpbuttonpressed(), t6zm.exe's server method table), and leaving the ground upward as well.
	if ( isdefined( self.codport_jump_watching ) )
		return;
	self.codport_jump_watching = 1;
	self endon( "disconnect" );
	for ( ;; )
	{
		if ( self jumpbuttonpressed() )
			self.codport_jumptime = gettime();
		else if ( !self isonground() )
		{
			v = self getvelocity();
			if ( v[2] > 50 )
				self.codport_jumptime = gettime();
		}
		wait 0.05;
	}
}

codport_flag_on( name )
{
	// On level: flag_exists() called on another entity reads that entity's own flags, and the gate
	// check runs on the zipline trigger -- it never saw a level flag and no gate ever opened (v83).
	return level flag_exists( name ) && flag( name );
}

codport_zipline_path( name )
{
	structs = getstructarray( name + "_codport_path", "targetname" );
	path = [];
	for ( i = 0; i < structs.size; i++ )
		path[int( structs[i].script_int )] = structs[i];
	return path;
}

codport_zipline_think()
{
	level endon( "end_game" );
	path = codport_zipline_path( self.target );
	self.codport_zip_state = "no path (" + path.size + " path points found)";
	// The readout the ride was proven with (codport_zipline_diag) is off: `codport_zipline_debug 1`.
	if ( getdvar( "codport_zipline_debug" ) == "1" )
		self thread codport_zipline_diag( path );
	if ( path.size < 2 )
		return;
	targets = getentarray( self.target, "targetname" );
	for ( i = 0; i < targets.size; i++ )
	{
		if ( targets[i].classname != "script_brushmodel" && targets[i].classname != "script_model" )
			continue;
		// the gate: Black Ops waits for the zones that lead to the line, then heaves it away; until
		// then its "Closed Set" prompt stands at the gate (zombie_coast v73: "no prompt").
		hint = spawn( "trigger_radius_use", targets[i].origin, 0, 96, 96 );
		hint triggerignoreteam();
		hint setcursorhint( "HINT_NOICON" );
		hint sethintstring( &"ZOMBIE_COAST_ZIPLINE_NO_ACCESS" );
		self.codport_zip_state = "gate closed";
		if ( self.target == "zipline_test1" )
		{
			while ( !codport_flag_on( "start_beach_group" ) || !( codport_flag_on( "shipfront_far_enter" ) || codport_flag_on( "shipfront_deck_storage" ) ) )
				wait 0.5;
		}
		else if ( isdefined( targets[i].script_string ) )
		{
			names = strtok( targets[i].script_string, " " );
			open = 0;
			while ( !open )
			{
				for ( n = 0; n < names.size; n++ )
				{
					if ( codport_flag_on( names[n] ) )
						open = 1;
				}
				wait 0.5;
			}
		}
		hint delete();
		targets[i] connectpaths();
		targets[i] thread codport_zipline_gate_away();
	}
	// The open line's prompt, at its start (v78: "there's no prompt for the zipline").
	prompt = spawn( "trigger_radius_use", path[0].origin, 0, 128, 128 );
	prompt triggerignoreteam();
	prompt setcursorhint( "HINT_NOICON" );
	prompt sethintstring( "Jump to ride the zipline" );
	self.codport_zip_state = "ready";
	// Riders are found by polling rather than by the trigger's notify: in v78 the notify never
	// reached this loop (no ride, and not even the "jump" reminder below), so touching the trigger
	// or standing within reach of the line's start both count. v86: players jumped from the ledge
	// and fell past a 96-unit reach, so the reach is wider, measured flat as well as from the
	// line, and being in the air near the line counts as the jump.
	reach = 160;
	for ( ;; )
	{
		wait 0.05;
		players = get_players();
		for ( i = 0; i < players.size; i++ )
		{
			who = players[i];
			if ( !isalive( who ) || isdefined( who.is_ziplining ) )
				continue;
			// In the line's trigger, or jumping at its start from no lower than the start itself: the
			// reach alone let players ride from the boat's bottom deck, under the line (v108).
			near = who istouching( self );
			if ( !near && !who isonground() && who.origin[2] >= path[0].origin[2] - 48 )
				near = distance2dsquared( who.origin, path[0].origin ) < reach * reach;
			if ( !near )
				continue;
			if ( who maps\mp\zombies\_zm_laststand::player_is_in_laststand() || who getstance() != "stand" )
				continue;
			// Black Ops' is_ok_to_zipline: standing, and the jump button held now or pressed in the
			// last 800 ms. Nothing else rides -- not Use, not walking in (v108: "you have to run a jump").
			if ( !who jumpbuttonpressed() && ( !isdefined( who.codport_jumptime ) || gettime() - who.codport_jumptime > 800 ) )
				continue;
			who.is_ziplining = 1;
			self.codport_zip_state = "riding";
			who thread codport_do_zipline( path, self );
		}
	}
}

// A readout while the ride is unproven on Black Ops II: near a line's start, every 1.5 seconds, its
// state and the rider's reach. `codport_zipline_debug 0` in the console turns it off.
codport_zipline_diag( path )
{
	level endon( "end_game" );
	for ( ;; )
	{
		wait 1.5;
		start = self.origin;
		if ( path.size > 0 )
			start = path[0].origin;
		players = get_players();
		for ( i = 0; i < players.size; i++ )
		{
			who = players[i];
			if ( distancesquared( who.origin, start ) > 450 * 450 && distancesquared( who.origin, self.origin ) > 450 * 450 )
				continue;
			d = int( distance2d( who.origin, start ) );
			dz = int( who.origin[2] - start[2] );
			who iprintln( "zipline " + self.target + ": " + self.codport_zip_state + " | touching " + who istouching( self ) + " | flat " + d + " height " + dz + " | ground " + who isonground() );
		}
	}
}

codport_zipline_gate_away()
{
	self notsolid();
	if ( isdefined( level._effect["poltergeist"] ) )
		playfx( level._effect["poltergeist"], self.origin );
	start = self.angles;
	num = randomintrange( 3, 5 );
	for ( i = 0; i < num; i++ )
	{
		t = randomfloatrange( 0.1, 0.4 );
		self rotateto( start + ( -5 + randomfloat( 10 ), -5 + randomfloat( 10 ), -5 + randomfloat( 10 ) ), t );
		wait( t - 0.05 );
	}
	self moveto( self.origin + ( 0, 0, 250 ), 1, 0.5 );
	self rotateto( self.angles + ( randomintrange( -20, 20 ), randomintrange( -20, 20 ), randomintrange( -20, 20 ) ), 0.75 );
	self waittill( "movedone" );
	if ( isdefined( level._effect["large_ceiling_dust"] ) )
		playfx( level._effect["large_ceiling_dust"], self.origin );
	self delete();
}

codport_do_zipline( path, trig )
{
	self endon( "disconnect" );
	mover = spawn( "script_model", path[0].origin );
	mover setmodel( "tag_origin" );
	dir = vectortoangles( path[1].origin - path[0].origin );
	mover.angles = ( 0, dir[1], 0 );
	// Whatever happens to this thread, the rider gets their weapons and movement back (zombie_coast
	// v73: "you just fall and lose your gun").
	self thread codport_zipline_failsafe( mover );
	self enableinvulnerability();
	self disableweapons();
	self allowcrouch( 0 );
	self allowprone( 0 );
	self allowsprint( 0 );
	self allowads( 0 );
	self allowmelee( 0 );
	self setstance( "stand" );
	// Linked to the carrier itself, not a tag: its model is only a name, and a link to a tag the
	// model lacks never carried the rider (v88-v91).
	self playerlinktodelta( mover, undefined, 0.5, 180, 180, 180, 180 );
	self.codport_on_zipline = 1;
	// Black Ops' player_enter_zipline: the rider's own view narrows and shakes, the others see the
	// rider hang from the line (the map's client script: zipline_rumble_and_quake,
	// zipline_player_setup), and the rider's own body is hidden.
	if ( isdefined( level._CF_PLAYER_ZIPLINE_RUMBLE_QUAKE ) )
		self setclientflag( level._CF_PLAYER_ZIPLINE_RUMBLE_QUAKE );
	if ( isdefined( level._CF_PLAYER_ZIPLINE_FAKE_PLAYER_SETUP ) )
		self setclientflag( level._CF_PLAYER_ZIPLINE_FAKE_PLAYER_SETUP );
	self hide();
	sound_ent = spawn( "script_origin", self.origin );
	sound_ent linkto( self );
	sound_ent playloopsound( "evt_zipline_slide" );
	wait_network_frame();
	// Black Ops' rider shoots: player_enter_zipline lowers the gun, then 0.75 s in enables weapons and fire for the
	// rest of the ride (no ADS, sprint or melee). The port kept them off until the landing (v178 testers: "you
	// should be able to use your gun on the ziplines like bo1").
	self thread codport_zipline_arm();
	// The ride: the carrier glides along each leg of the line (moveto is interpolated on every
	// client, so the rider moves smoothly with it). Only if the rider is somehow left a long way off
	// the line are they put back on it: v91 re-placed them every 48 units and they wobbled.
	offset = self.origin - mover.origin;
	for ( i = 1; i < path.size && isdefined( self ) && isalive( self ); i++ )
	{
		t = int( path[i].script_noteworthy ) / 1000;
		if ( t < 0.05 )
			t = 0.05;
		mover moveto( path[i].origin, t );
		end_time = gettime() + int( t * 1000 );
		while ( gettime() < end_time )
		{
			wait 0.05;
			if ( !isdefined( self ) || !isalive( self ) )
				break;
			if ( distancesquared( self.origin, mover.origin + offset ) > 160 * 160 )
				self setorigin( mover.origin + offset );
		}
		mover.origin = path[i].origin;
	}
	// Black Ops' move_to_safe_landing_spot: a landing struct no other player stands on
	lands = getstructarray( trig.target, "targetname" );
	spot = undefined;
	for ( tries = 0; !isdefined( spot ) && lands.size > 0 && tries < 100; tries++ )
	{
		for ( i = 0; i < lands.size; i++ )
		{
			if ( codport_zipline_land_free( lands[i].origin ) )
			{
				spot = lands[i].origin;
				break;
			}
		}
		if ( !isdefined( spot ) )
			wait 0.05;
	}
	sound_ent delete();
	self codport_zipline_release( mover );
	if ( isdefined( spot ) )
		self setorigin( spot );
	earthquake( randomfloatrange( 0.35, 0.45 ), randomfloatrange( 0.25, 0.5 ), self.origin, 100 );
	wait 2;
	self.is_ziplining = undefined;
}

// Everything the ride took, given back; safe to run twice.
codport_zipline_arm()
{
	self endon( "disconnect" );
	wait 0.75;
	if ( is_true( self.codport_on_zipline ) )
		self enableweapons();
}

codport_zipline_release( mover )
{
	if ( isdefined( level._CF_PLAYER_ZIPLINE_RUMBLE_QUAKE ) )
		self clearclientflag( level._CF_PLAYER_ZIPLINE_RUMBLE_QUAKE );
	if ( isdefined( level._CF_PLAYER_ZIPLINE_FAKE_PLAYER_SETUP ) )
		self clearclientflag( level._CF_PLAYER_ZIPLINE_FAKE_PLAYER_SETUP );
	self unlink();
	if ( isdefined( mover ) )
		mover delete();
	self show();
	self enableweapons();
	self allowcrouch( 1 );
	self allowprone( 1 );
	self allowsprint( 1 );
	self allowads( 1 );
	self allowmelee( 1 );
	self disableinvulnerability();
	self.codport_on_zipline = undefined;
	// Last: it ends the failsafe, which may be the thread running this.
	self notify( "codport_zipline_done" );
}

// The longest ride takes about 6 seconds; if the ride thread has not handed everything back after
// 15, it died, so do it here.
codport_zipline_failsafe( mover )
{
	self endon( "disconnect" );
	self endon( "codport_zipline_done" );
	wait 15;
	self.is_ziplining = undefined;
	self codport_zipline_release( mover );
}

codport_zipline_land_free( spot )
{
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		if ( players[i] != self && distancesquared( players[i].origin, spot ) < 3600 )
			return false;
	}
	return true;
}
"""

_FROST_GUARD = """	// codport: one frost thread at a time, and none at all for a repeat of the state the player
	// is already in. The client VM ran out of variables 36 seconds into a session: one function,
	// coast_water_frost_retreat, held 44,230 of 65,536 child variables across 4,528 threads,
	// because Black Ops II delivers this callback far more often than the state changes.
	if ( IsDefined(self._coast_frost_set) && self._coast_frost_set == set )
	{
		return;
	}
	self._coast_frost_set = set;
	self notify("coast_frost_state_change");
"""

_FROST_ANCHOR = """	if ( IsDefined(newEnt) && newEnt )
	{
		return;
	}
	if ( set )
	{
		self notify("frost_invade");
		self thread coast_water_frost_invade();
	}"""

_COAST_WATER = "maps/mp/zombie_coast_water.gsc"
_COAST_DIRECTOR = "maps/mp/zombie_coast_ai_director.gsc"

#: Black Ops' SetWaterSheeting( 1, 7 ) -- George's wave running down the screens of the players standing
#: in the sea -- is a client function in Black Ops II (startwatersheetingfx): the server names the
#: player, whose client starts it.
_COAST_SHEETING_CLIENT = r"""
codport_water_sheeting()
{
	// Black Ops' setup_water_physics: SetClientDvars( "phys_buoyancy", 1 ) on every player, so
	// physics objects float on the sea. Black Ops II has no SetClientDvars; each client sets its own.
	setdvar( "phys_buoyancy", "1" );
	// The client predicts the slide itself, so it needs Black Ops' slide speed too (codport_bo1_movement).
	setdvar( "player_sliding_wishspeed", "450" );
	waitforclient( 0 );
	players = getlocalplayers();
	for ( i = 0; i < players.size; i++ )
		level thread codport_water_sheeting_for( i );
}

codport_water_sheeting_for( localclientnum )
{
	for ( ;; )
	{
		players = getlocalplayers();
		if ( isdefined( players[localclientnum] ) )
		{
			level waittill( "codport_sheet_" + players[localclientnum] getentitynumber() );
			startwatersheetingfx( localclientnum, 7.0 );
		}
		else
			wait 1;
	}
}

codport_vision_restore()
{
	// codport: Black Ops II's PhD Flopper (Origins' script) flashes its vision through the vision
	// manager; when the flash ends, the manager hands the view back to its fog-volume monitor, not
	// to the map's own vision list (Black Ops' _zombie_visionset_list, zombie_coast_2 and the
	// blizzard's). The flash's sepia stayed on (v105). Each time the manager lets go, the highest
	// vision on each player's list is put back, as Black Ops' own brief flash left it.
	for ( ;; )
	{
		level waittill( "visionset_manager_none_state" );
		// After the fog-volume monitor's own first set (it waits 0.01 and sets once per change).
		wait 0.25;
		players = getlocalplayers();
		for ( i = 0; i < players.size; i++ )
		{
			if ( !isdefined( players[i]._zombie_visionset_list ) || players[i]._zombie_visionset_list.size == 0 )
				continue;
			vision = players[i] clientscripts\mp\zombies\_zm::zombie_highest_vision_set_apply();
			if ( isdefined( vision ) )
				visionsetnaked( i, vision, 0.5 );
		}
	}
}
"""

#: Black Ops' zipline narrows the rider's view from 65 to 55 degrees over 0.75 s and widens it again
#: on landing (zombie_coast_player_zipline.csc lerp_fov, by SetClientDvar( "cg_fov" ), which Black Ops
#: II lacks). The rider's client narrows its own view in the same proportion through cg_fovScale, so
#: each player's field of view setting is kept. v160 set it from the server instead (setclientfov /
#: resetfov): the server reads the host's cg_fov for every rider, and resetfov left the view at 65
#: ("the ziplines change my fov to 65 and it sticks", with a field of view of 120).
_COAST_ZIPLINE_CLIENT = "clientscripts/mp/zombie_coast_player_zipline.csc"
_COAST_ZIPLINE_FOV_ANCHOR = "\nlerp_fov(time, basefov, destfov)\n{\n"
_COAST_ZIPLINE_FOV = r"""
lerp_fov( time, basefov, destfov )
{
	// codport: the rider's own field of view, narrowed by destfov / Black Ops' 65 (see map_patches.py).
	level notify( "stop_lerping_thread" );
	level endon( "stop_lerping_thread" );
	if ( !isdefined( level.codport_fov_scale ) )
		level.codport_fov_scale = clientscripts\mp\_utility::getdvarfloatdefault( "cg_fovScale", 1 );
	from = clientscripts\mp\_utility::getdvarfloatdefault( "cg_fovScale", 1 );
	to = level.codport_fov_scale * destfov / level.default_fov;
	incs = int( time / 0.05 );
	if ( incs < 1 )
		incs = 1;
	for ( i = 1; i <= incs; i++ )
	{
		setdvarfloat( "cg_fovScale", from + ( to - from ) * i / incs );
		wait 0.05;
	}
	if ( destfov == level.default_fov )
		level.codport_fov_scale = undefined;
}

codport_black_ops_lerp_fov(time, basefov, destfov)
{
"""

#: Black Ops' frost screen on Black Ops II (codport/convert/frost_overlay.py): the client script's
#: timing -- 30 seconds to full while in the water, easing back out half a second after leaving --
#: drives a full-screen hud element through the baked coverage stages.
_COAST_FROST = r"""
codport_frost_precache()
{
	// codport: Black Ops' frost filter has no Black Ops II shader; its coverage is baked into
	// these stages from the map's own frost image (codport/convert/frost_overlay.py).
	level.codport_frost_step = 0.075;
	level.codport_frost_stages = [];
	for ( i = 1; i <= 8; i++ )
	{
		level.codport_frost_stages[level.codport_frost_stages.size] = "codport_frost_0" + i;
	}
	for ( i = 0; i < level.codport_frost_stages.size; i++ )
	{
		precacheshader( level.codport_frost_stages[i] );
	}
	// The block of ice a frozen player stands in (codport_ice_hold).
	precachemodel( "p_zom_freeze_effect_ice" );
	// Black Ops' frost filter with its own shader, when the build carried it (codport_2d_frost).
	if ( GetDvarInt( "codport_frost_shader" ) != 2 )
	{
		level.codport_frost_filter = "codport_2d_frost";
		precacheshader( level.codport_frost_filter );
	}
}

codport_frost_overlay( on )
{
	// codport: by default the map's client script draws Black Ops' frost itself, as a filter pass
	// under the HUD (generic_filter_frost). `codport_frost_shader` 1 draws it here as a HUD element
	// instead, 2 as the baked stages.
	if ( GetDvarInt( "codport_frost_shader" ) == 0 )
		return;
	self notify( "codport_frost_change" );
	self endon( "codport_frost_change" );
	self endon( "disconnect" );
	if ( !IsDefined( self._codport_frost_time ) )
	{
		self._codport_frost_time = 0;
	}
	if ( !on )
	{
		wait 0.5;
	}
	last = GetTime();
	while ( 1 )
	{
		wait 0.1;
		now = GetTime();
		if ( on )
		{
			self._codport_frost_time = self._codport_frost_time + ( now - last );
			if ( self._codport_frost_time > 30000 )
			{
				self._codport_frost_time = 30000;
			}
		}
		else
		{
			self._codport_frost_time = self._codport_frost_time - ( now - last );
			if ( self._codport_frost_time < 0 )
			{
				self._codport_frost_time = 0;
			}
		}
		last = now;
		self codport_frost_show( self._codport_frost_time / 30000 );
		if ( !on && self._codport_frost_time <= 0 )
		{
			return;
		}
	}
}

codport_frost_show( opacity )
{
	// The debug menu's "Hide frost screen": only the view's frost, never the ice block.
	if ( GetDvarInt( "codport_frost_hide" ) )
		opacity = 0;
	// Black Ops' own frost filter, its shader translated and compiled (codport/shaders): one full-screen
	// element whose alpha is the filter's opacity (Black Ops' scriptVector0.x), the frame warped through
	// the frost exactly as Black Ops draws it. `codport_frost_shader 2` falls back to the baked stages.
	if ( IsDefined( level.codport_frost_filter ) )
	{
		if ( opacity <= 0 )
		{
			if ( IsDefined( self._codport_frost_hud ) )
			{
				self._codport_frost_hud Destroy();
				self._codport_frost_hud = undefined;
			}
			return;
		}
		if ( !IsDefined( self._codport_frost_hud ) )
		{
			hud = NewClientHudElem( self );
			hud.x = 0;
			hud.y = 0;
			hud.alignx = "left";
			hud.aligny = "top";
			hud.horzalign = "fullscreen";
			hud.vertalign = "fullscreen";
			hud.foreground = 0;
			hud.sort = -10;
			hud.hidewheninmenu = 1;
			hud SetShader( level.codport_frost_filter, 640, 480 );
			self._codport_frost_hud = hud;
			self thread codport_frost_clear_on_death();
		}
		if ( opacity > 1 )
			opacity = 1;
		self._codport_frost_hud.alpha = opacity;
		return;
	}
	// Without it: the baked stages, and the warp as a blur rising with the frost (v96: "really blurry
	// and fuzzy in bo1", the stages alone only laid the frost over the view).
	blur = Int( opacity * 15 + 0.5 ) / 10;
	if ( !IsDefined( self._codport_frost_blur ) || self._codport_frost_blur != blur )
	{
		self._codport_frost_blur = blur;
		self setblur( blur, 0.2 );
	}
	if ( !IsDefined( level.codport_frost_stages ) )
	{
		return;
	}
	stage = Int( opacity / level.codport_frost_step );
	if ( stage > level.codport_frost_stages.size )
	{
		stage = level.codport_frost_stages.size;
	}
	if ( stage < 1 )
	{
		if ( IsDefined( self._codport_frost_hud ) )
		{
			self._codport_frost_hud Destroy();
			self._codport_frost_hud = undefined;
		}
		self._codport_frost_stage = 0;
		return;
	}
	if ( !IsDefined( self._codport_frost_hud ) )
	{
		hud = NewClientHudElem( self );
		hud.x = 0;
		hud.y = 0;
		hud.alignx = "left";
		hud.aligny = "top";
		hud.horzalign = "fullscreen";
		hud.vertalign = "fullscreen";
		hud.foreground = 0;
		hud.sort = -10;
		hud.hidewheninmenu = 1;
		hud.alpha = 1;
		self._codport_frost_hud = hud;
		self._codport_frost_stage = 0;
		self thread codport_frost_clear_on_death();
	}
	if ( self._codport_frost_stage != stage )
	{
		self._codport_frost_hud SetShader( level.codport_frost_stages[stage - 1], 640, 480 );
		self._codport_frost_stage = stage;
	}
}

codport_frost_clear_on_death()
{
	self endon( "disconnect" );
	self notify( "codport_frost_watch" );
	self endon( "codport_frost_watch" );
	self waittill_any( "death", "spawned_spectator", "player_revived" );
	self codport_frost_overlay_clear();
}

codport_frost_overlay_clear()
{
	self notify( "codport_frost_change" );
	self._codport_frost_time = 0;
	self codport_frost_show( 0 );
}
"""

#: Frozen in the sea. Black Ops held the player with FreezeControls, which on Black Ops II also locks
#: the view and the knife, and the only way out was a damage trigger around them that teammates
#: knife; solo nobody could (zombie_coast v86: "just frozen and can't look around nor move"). The
#: player is now held in place with the view free, the frost at full, and three knifes of their own
#: break the ice, as a teammate's would.
_COAST_ICE = r"""
codport_ice_hold( on )
{
	if ( on )
	{
		self setmovespeedscale( 0 );
		self allowjump( 0 );
		self allowsprint( 0 );
		self allowprone( 0 );
		self allowads( 0 );
		self codport_frost_show( 1 );
		// The ice itself, for everyone to see: Black Ops drew it as an effect from a player client
		// flag that other players do not reliably receive (v87: "ice cube don't show").
		if ( !IsDefined( self.codport_ice_block ) )
		{
			block = Spawn( "script_model", self.origin );
			block SetModel( "p_zom_freeze_effect_ice" );
			block.angles = ( 0, self.angles[1], 0 );
			// Made for a zombie's freeze, 54 units tall; a standing player stood out of it (v173 hot-patch: "too
			// small"). Black Ops II's script models cannot be scaled, so a second block, turned, stacks on it.
			top = Spawn( "script_model", self.origin + ( 0, 0, 38 ) );
			top SetModel( "p_zom_freeze_effect_ice" );
			top.angles = ( 0, self.angles[1] + 180, 0 );
			self.codport_ice_top = top;
			// Everyone sees the ice, the frozen player too (the user, 2026-10-06: "i want the ice to show"); Black
			// Ops showed it only to the others and filled the frozen player's view with frost. Linked to the
			// player it did not show (v173, "you don't see the ice"), so it is placed like the zombies' block.
			self.codport_ice_block = block;
			self thread codport_ice_block_cleanup();
			self thread codport_ice_block_follow( block );
		}
		self.codport_iced = 1;
		return;
	}
	if ( IsDefined( self.codport_ice_block ) )
	{
		self.codport_ice_block Delete();
		self.codport_ice_block = undefined;
	}
	if ( IsDefined( self.codport_ice_top ) )
	{
		self.codport_ice_top Delete();
		self.codport_ice_top = undefined;
	}
	self.codport_iced = undefined;
	self setmovespeedscale( 1 );
	self allowjump( 1 );
	self allowsprint( 1 );
	self allowprone( 1 );
	self allowads( 1 );
}

codport_ice_block_follow( block )
{
	self endon( "disconnect" );
	while ( IsDefined( block ) && IsDefined( self.codport_ice_block ) && self.codport_ice_block == block )
	{
		block.origin = self.origin;
		if ( IsDefined( self.codport_ice_top ) )
			self.codport_ice_top.origin = self.origin + ( 0, 0, 38 );
		wait 0.05;
	}
}

codport_ice_block_cleanup()
{
	block = self.codport_ice_block;
	top = self.codport_ice_top;
	self waittill_any( "death", "disconnect", "spawned_spectator", "player_revived" );
	if ( IsDefined( block ) )
	{
		block Delete();
	}
	if ( IsDefined( top ) )
	{
		top Delete();
	}
	if ( IsDefined( self ) )
	{
		self.codport_iced = undefined;
	}
}

codport_ice_knife_out( ice_trigger )
{
	self endon( "death" );
	self endon( "disconnect" );
	ice_trigger endon( "death" );
	hits = 0;
	was = self meleebuttonpressed();
	while ( isdefined( ice_trigger ) && is_true( self.is_frozen ) )
	{
		// Held at full frost while frozen, whatever the water script's frost is doing.
		self codport_frost_show( 1 );
		now = self meleebuttonpressed();
		if ( now && !was )
		{
			hits++;
			self playsound( "zmb_ice_shatter" );
			earthquake( 0.2, 0.2, self.origin, 50 );
			if ( hits >= 3 )
			{
				ice_trigger notify( "damage", 1, self );
				return;
			}
		}
		was = now;
		wait 0.05;
	}
}
"""

_COAST_HUMANGUN = "maps/mp/_zombiemode_weap_humangun.gsc"
_COAST_DISTANCE = "maps/mp/zombie_coast_distance_tracking.gsc"
_COAST_LIGHTHOUSE = "maps/mp/zombie_coast_lighthouse.gsc"
_EXPLOSIVE_NEAR = r"""
// codport: explosives near the egg's power sources (codport/gsc/map_patches.py).
codport_is_explosive_mod( mod )
{
	if ( !IsDefined( mod ) )
		return 0;
	return mod == "MOD_GRENADE" || mod == "MOD_GRENADE_SPLASH" || mod == "MOD_PROJECTILE" || mod == "MOD_PROJECTILE_SPLASH" || mod == "MOD_EXPLOSIVE";
}

// Measured from the trigger and from the power source it targets, where its field burns and players throw:
// the trigger's own origin is a brush model's, off to the side, and a Semtex stuck on the source itself fell
// outside the old 150 units of it (tester list: "Semtex explosions don't reliably damage or activate the Easter
// Egg generators, even when they explode at the correct location").
codport_explosion_near( radius )
{
	self endon( "death" );
	level endon( "hgd" );
	field = undefined;
	if ( IsDefined( self.target ) )
		field = getstruct( self.target, "targetname" );
	for ( ;; )
	{
		level waittill( "codport_explosion", origin, attacker, mod );
		if ( !IsDefined( self ) || is_true( self._source_damaged ) )
			continue;
		near = DistanceSquared( origin, self.origin ) < radius * radius;
		if ( !near && IsDefined( field ) )
			near = DistanceSquared( origin, field.origin ) < radius * radius;
		if ( near )
			self notify( "damage", 100, attacker, ( 0, 0, 1 ), origin, mod, "", "" );
	}
}

// Every player's thrown grenades and fired rockets, where they burst. Started once.
codport_explosive_watch()
{
	if ( is_true( level.codport_explosive_watch ) )
		return;
	level.codport_explosive_watch = 1;
	level endon( "hgd" );
	for ( ;; )
	{
		players = GetPlayers();
		for ( i = 0; i < players.size; i++ )
		{
			if ( !is_true( players[i].codport_explosive_watch ) )
			{
				players[i].codport_explosive_watch = 1;
				players[i] thread codport_explosive_throws();
			}
		}
		wait 1;
	}
}

codport_explosive_throws()
{
	self endon( "disconnect" );
	level endon( "hgd" );
	for ( ;; )
	{
		msg = self waittill_any_return( "grenade_fire", "missile_fire" );
		// waittill_any_return drops the notify's arguments: the newest projectile is found by its owner.
		wait 0.05;
		grenades = arraycombine( GetEntArray( "grenade", "classname" ), GetEntArray( "rocket", "classname" ), 0, 0 );
		for ( i = 0; i < grenades.size; i++ )
		{
			if ( IsDefined( grenades[i].owner ) && grenades[i].owner == self && !is_true( grenades[i].codport_tracked ) )
			{
				grenades[i].codport_tracked = 1;
				grenades[i] thread codport_track_burst( self, msg == "missile_fire" );
			}
		}
	}
}

codport_track_burst( owner, missile )
{
	origin = self.origin;
	while ( IsDefined( self ) )
	{
		origin = self.origin;
		wait 0.05;
	}
	mod = "MOD_GRENADE_SPLASH";
	if ( missile )
		mod = "MOD_PROJECTILE_SPLASH";
	level notify( "codport_explosion", origin, owner, mod );
}
"""
_RESEND_CLIENTNOTIFY = r"""
// codport: a client notify sent again a few times, half a second apart (codport/gsc/map_patches.py).
codport_resend_clientnotify( note, times )
{
	for ( i = 0; i < times; i++ )
	{
		wait 0.5;
		clientnotify( note );
	}
}
"""

#: The egg's human runs for the lighthouse light (`level._humangun_escape_override`) on a plain
#: SetGoalPos. On Black Ops II its path up the lighthouse can fail -- the goal off the carried path
#: nodes, or a traversal the human's tree lacks -- and it stood below (zombie_coast v86: "the human
#: doesn't go up"). When it reports a bad path or stops closing on the light for 4 seconds, it is
#: carried the rest of the way.
#: Black Ops' get_closest_valid_player merges the V-R11's humans (`level._zombie_human_array`) into the
#: players and returns one outright when it is the closest. Black Ops II's kept both lines but first drops
#: every entry is_player_valid rejects -- and it rejects anything that is not a player -- so no zombie ever
#: chased a human (v129). Its closest_player_override hook runs on what is left; this one puts the humans
#: back and picks as Black Ops did (by path when the level asks, else straight-line closest).
_HUMANGUN_ATTRACT = r"""
// codport: Black Ops' choice of target with the V-R11's humans in it (codport/gsc/map_patches.py).
codport_humangun_closest( origin, players )
{
	if ( is_true( level._zombie_using_humangun ) && IsDefined( level._zombie_human_array ) )
	{
		for ( i = 0; i < level._zombie_human_array.size; i++ )
		{
			human = level._zombie_human_array[i];
			if ( IsDefined( human ) && IsAlive( human ) && ( !IsDefined( self ) || human != self ) )
			{
				players[players.size] = human;
			}
		}
	}
	if ( is_true( level.calc_closest_player_using_paths ) )
	{
		return get_closest_player_using_paths( origin, players );
	}
	return GetClosest( origin, players );
}
"""

_COAST_HUMAN_ASSIST = r"""
codport_human_escape_assist()
{
	self endon( "death" );
	self endon( "humangun_zombie_2nd_hit_response" );
	if ( !IsDefined( level._humangun_escape_override ) )
	{
		return;
	}
	goal = level._humangun_escape_override.origin;
	best = Distance( self.origin, goal );
	stalled = 0;
	self thread codport_human_bad_path_watch();
	while ( IsDefined( level._humangun_escape_override ) && Distance( self.origin, goal ) > 48 )
	{
		wait 0.5;
		d = Distance( self.origin, goal );
		if ( d < best - 16 )
		{
			best = d;
			stalled = 0;
		}
		else
		{
			stalled += 0.5;
		}
		if ( stalled >= 4 || is_true( self.codport_bad_path ) )
		{
			mover = Spawn( "script_model", self.origin );
			mover SetModel( "tag_origin" );
			self LinkTo( mover );
			t = Distance( self.origin, goal ) / 180;
			if ( t < 0.5 )
			{
				t = 0.5;
			}
			mover MoveTo( goal, t );
			mover waittill( "movedone" );
			self Unlink();
			mover Delete();
			return;
		}
	}
}

codport_human_bad_path_watch()
{
	self endon( "death" );
	self waittill( "bad_path" );
	self.codport_bad_path = 1;
}
"""

#: The egg's human, rising in the light, has to be shot: `rising_watch` counts 5000 damage a player
#: before it lets the part fall. Black Ops shielded it with magic_bullet_shield and left it on the
#: allies' team; on Black Ops II players cannot hurt allied AI, so no shot ever counted (v87: "the
#: human rised up but he doesn't ever drop the part"). It goes back to the zombies' team -- it is
#: linked to the light and ignored by them -- and its health is refilled on every hit.
_COAST_EGG_SHIELD = r"""
codport_egg_human_shield()
{
	self endon( "death" );
	self endon( "codport_egg_unshield" );
	self.team = "axis";
	self.aiteam = "axis";
	self.maxhealth = 1000000;
	self.health = self.maxhealth;
	for ( ;; )
	{
		self waittill( "damage" );
		self.health = self.maxhealth;
	}
}
"""

_COAST_EGGS = "maps/mp/zombie_coast_eggs.gsc"

#: The egg's sacrifice step waits for a V-R11 "human" to touch `trig_human_into_the_light`, a trigger
#: for allied AI only (spawnflags 2). Black Ops made the human by switching the zombie's team to allies;
#: whether Black Ops II refreshes an actor's trigger contents on that switch is unverified, and in v79
#: the step "can't be done". The human is found by polling instead of by the trigger's notify.
_COAST_HUMAN_IN_LIGHT = r"""
codport_wait_human_in_light( trig )
{
	for ( ;; )
	{
		humans = level._zombie_human_array;
		if ( IsDefined( humans ) )
		{
			for ( i = 0; i < humans.size; i++ )
			{
				h = humans[i];
				if ( IsDefined( h ) && IsAlive( h ) && IsDefined( h.animname ) && h.animname == "human_zombie" && h IsTouching( trig ) )
				{
					return h;
				}
			}
		}
		wait 0.1;
	}
}
"""

_CROSSBOW = "maps/mp/_zombiemode_weap_crossbow.gsc"

#: Black Ops' crossbow. Its bolt watcher quit unless the `zombiemode` dvar was "1", which Black Ops II
#: never sets, started only for players connecting after it (not the host) and ended at a player's
#: death -- so no bolt ever drew zombies (v87: "the bow does not attract zombies"). The upgraded bolt's
#: revive lived in Black Ops' common last-stand script, which no map carries: a downed player the bolt
#: lands on is revived by whoever fired it.
_CROSSBOW_FIX = r"""
codport_crossbow_present_players()
{
	flag_wait( "initial_blackscreen_passed" );
	players = get_players();
	for ( i = 0; i < players.size; i++ )
	{
		players[i] thread watch_for_monkey_bolt();
	}
}

codport_bolt_revive( shooter )
{
	self endon( "death" );
	for ( i = 0; i < 200; i++ )
	{
		wait 0.05;
		if ( !IsDefined( self ) || !IsDefined( shooter ) )
		{
			return;
		}
		players = get_players();
		for ( p = 0; p < players.size; p++ )
		{
			who = players[p];
			if ( who == shooter || !who maps\mp\zombies\_zm_laststand::player_is_in_laststand() )
			{
				continue;
			}
			if ( DistanceSquared( who.origin + ( 0, 0, 30 ), self.origin ) < 72 * 72 )
			{
				who maps\mp\zombies\_zm_laststand::auto_revive( shooter );
				return;
			}
		}
	}
}
"""

_TESLA = "maps/mp/_zombiemode_weap_tesla.gsc"
_DOLLS = "maps/mp/_zombiemode_weap_nesting_dolls.gsc"

#: The Wunder Waffe's "a shot is still being processed" count is reset only at the end of
#: tesla_damage_init. Its arc waits a network frame and then reads the struck zombie's head tag; on
#: Black Ops II a zombie the bolt itself killed can be gone by then, the call is a script error that
#: ends the chain, the count is never reset, and every later shot is refused (v83: "wonderwaffe only
#: works once then stops killing zombies"). The arc now stops when its zombie is gone, and a guard
#: resets the count if a chain dies anyway.
_TESLA_GUARD = r"""
codport_tesla_reset_guard( player )
{
	player endon( "disconnect" );
	wait 3;
	if ( isdefined( player.tesla_enemies_hit ) && player.tesla_enemies_hit > 0 )
		player.tesla_enemies_hit = 0;
}
"""

MAP_PATCHES: dict[str, MapPatchSet] = {
    ALL_MAPS: MapPatchSet(
        scripts=[
            TextPatch(_TESLA, "\ttesla_flag_hit(self, true);\n\twait_network_frame();\n",
                      "\ttesla_flag_hit(self, true);\n\twait_network_frame();\n"
                      "\t// codport: the struck zombie may be gone after the wait (codport/gsc/map_patches.py).\n"
                      "\tif ( !IsDefined(self) )\n\t{\n\t\treturn;\n\t}\n",
                      "the Wunder Waffe's arc stops when its zombie is gone"),
            TextPatch(_TESLA, "\tself tesla_arc_damage(self, player, 1);\n",
                      "\tplayer thread codport_tesla_reset_guard( player );\n\tself tesla_arc_damage(self, player, 1);\n",
                      "the Wunder Waffe cannot stay locked after a failed shot"),
            AppendPatch(_TESLA, _TESLA_GUARD, "the Wunder Waffe reset guard"),
            TextPatch(_COAST_HUMANGUN, "\tlevel._zombie_using_humangun = true;\n",
                      "\tlevel._zombie_using_humangun = true;\n"
                      "\tlevel.closest_player_override = ::codport_humangun_closest;\n",
                      "zombies chase a V-R11 human as Black Ops' did"),
            AppendPatch(_COAST_HUMANGUN, _HUMANGUN_ATTRACT, "the V-R11 human in the zombies' choice of target"),
            # A sound on a grenade spawned this frame is dropped: the client has not got the entity
            # yet (v108: "the dolls ... don't make their popping noise when they all pop out").
            TextPatch(_DOLLS, '\t\tgrenade PlaySound("wpn_nesting_pop_npc");\n',
                      '\t\tplaysoundatposition( "wpn_nesting_pop_npc", origin );\n',
                      "the nesting dolls pop where they burst"),
            TextPatch(_CROSSBOW, "watch_for_monkey_bolt()\n{\n\tself endon(\"death\");\n\tself endon(\"disconnect\");\n\tif ( GetDvar(#\"zombiemode\") != \"1\" )\n\t{\n\t\treturn;\n\t}\n",
                      "watch_for_monkey_bolt()\n{\n\t// codport: one watcher a player, for the whole game (codport/gsc/map_patches.py).\n\tself notify(\"codport_bolt_watch\");\n\tself endon(\"codport_bolt_watch\");\n\tself endon(\"disconnect\");\n",
                      "the crossbow's bolt watcher runs on Black Ops II (no zombiemode dvar) and survives death"),
            TextPatch(_CROSSBOW, "\tlevel thread crossbow_on_player_connect();\n}\n",
                      "\tlevel thread crossbow_on_player_connect();\n\tlevel thread codport_crossbow_present_players();\n}\n",
                      "players already in the game get the bolt watcher"),
            TextPatch(_CROSSBOW, "\t\t\t\tgrenade thread crossbow_monkey_bolt(self);\n",
                      "\t\t\t\tgrenade thread crossbow_monkey_bolt(self);\n\t\t\t\tgrenade thread codport_bolt_revive(self);\n",
                      "the upgraded bolt revives a downed player it lands on"),
            AppendPatch(_CROSSBOW, _CROSSBOW_FIX, "the crossbow's players and revive"),
        ],
        rewrites=[
            # Black Ops' scripts tell the director apart by animname; the ported director keeps Black
            # Ops II's zombie animname (its animations are looked up by it) and is marked is_director.
            # v85: the flinger launched and killed George ("dies instantly").
            RegexPatch(r'(?:isdefined|IsDefined)\(\s*([\w\[\]]+)\.animname\s*\)\s*&&\s*\1\.animname\s*==\s*"director_zombie"',
                       r"is_true( \1.is_director )", "director checks by is_director"),
            RegexPatch(r'([\w\[\]]+)\.animname\s*==\s*"director_zombie"', r"is_true( \1.is_director )",
                       "director checks by is_director"),
            # A door's script_sound is rewritten from the map's add_sound key to the alias Black Ops II's
            # door code plays (codport.bo2.zombies_entities.resolve_sound_keys); the alias is registered
            # as its own key too, so Black Ops II's key lookups (play_sound_at_pos, play_sound_on_ent)
            # still find it. zombie_coast's doors opened in silence until v161.
            RegexPatch(r'(?m)^([ \t]*)((?:[\w\\]+::)?add_sound)\(\s*"([^"]+)"\s*,\s*"([^"]+)"\s*\);[ \t]*(?=\r?$)',
                       r'\1\2("\3", "\4");\n\1\2("\4", "\4");', "each sound alias is its own add_sound key"),
            # A use trigger spawned by script has no team, and Black Ops II's use list skips such a
            # trigger for every player (uselist_skip_team) until triggerignoreteam: its prompt shows and
            # Use does nothing. Black Ops II's own script-spawned triggers all call it (v160: Mule Kick
            # "not purchasable"; the zipline prompt's notify never came, v78).
            RegexPatch(SPAWNED_USE_TRIGGER, r"\g<0>\n\1\2 triggerignoreteam();",
                       "spawned use triggers usable by every team"),
        ],
    ),
    "zombie_coast": MapPatchSet(
        scripts=[
            TextPatch(
                _COAST_SERVER,
                '\tflag_wait("begin_spawning");\n\tflag_clear("spawn_zombies");\n',
                '\tflag_wait("begin_spawning");\n'
                "\t// codport: Black Ops holds every zombie until George Romero, its director AI, has emerged\n"
                "\t// (codport/gsc/director.py). Without his spawner, or if he has not appeared 20 seconds\n"
                "\t// after spawning begins, zombies spawn without him (2026-09-17: none ever spawned).\n"
                '\tif ( !IsDefined( GetEnt( "boss_zombie_spawner", "targetname" ) ) )\n'
                "\t{\n\t\treturn;\n\t}\n"
                '\tflag_clear("spawn_zombies");\n',
                "zombies spawn without waiting for a director that never appears",
            ),
            TextPatch(
                _COAST_SERVER,
                "\tdirector_zomb = undefined;\n\twhile ( !IsDefined(director_zomb) )\n\t{\n",
                "\tdirector_zomb = undefined;\n\tcodport_until = GetTime() + 20000;\n"
                "\twhile ( !IsDefined(director_zomb) )\n\t{\n"
                "\t\tif ( GetTime() > codport_until )\n\t\t{\n\t\t\tflag_set(\"spawn_zombies\");\n\t\t\treturn;\n\t\t}\n"
                "\t\tif ( IsDefined( level.zombie_director ) && IsAlive( level.zombie_director ) )\n\t\t{\n"
                "\t\t\tdirector_zomb = level.zombie_director;\n\t\t\tbreak;\n\t\t}\n",
                "the director wait gives up after 20 seconds and finds the ported George",
            ),
            TextPatch(
                _COAST_SERVER,
                "\tmaps\\mp\\zombie_coast_ai_director::init();\n",
                "\tmaps\\mp\\zombie_coast_ai_director::init();\n"
                "\t// codport: George Romero on Black Ops II's zombie AI (codport/gsc/director.py).\n"
                "\tcodport_george_init();\n",
                "George Romero",
            ),
            AppendPatch(_COAST_SERVER, GEORGE_SERVER, "George Romero's behaviour"),
            TextPatch(_COAST_SERVER, "coast_custom_third_person_override(entity_num)\n{\n",
                      "coast_custom_third_person_override(entity_num)\n{\n"
                      "\t// codport: Black Ops II grunts for the characters Black Ops gave none (codport/bo2/character_exerts.py).\n"
                      "\tself thread codport_character_exerts();\n",
                      "the characters' hurt and knife grunts"),
            AppendPatch(_COAST_SERVER, _character_exerts.server_script("zombie_coast"), "the characters' exert table"),
            TextPatch(_COAST_CLIENT, "main()\n{\n",
                      "main()\n{\n"
                      "\t// codport: the characters' knife-swing grunts (codport/bo2/character_exerts.py).\n"
                      "\tlevel.setupcustomcharacterexerts = ::codport_client_character_exerts;\n",
                      "the client's exert table hook"),
            AppendPatch(_COAST_CLIENT, _character_exerts.client_script("zombie_coast"), "the client's exert table"),
            # The debug menu's "Hide frost screen" (codport_frost_hide): the frost filling the view is left out so
            # the ice block around a frozen player can be seen; the ice itself stays.
            TextPatch(_COAST_CLIENT,
                      "codport_set_filter_frost_opacity(player, filterid, opacity)\n{\n",
                      "codport_set_filter_frost_opacity(player, filterid, opacity)\n{\n"
                      "\tif ( GetDvarInt( \"codport_frost_hide\" ) )\n\t\topacity = 0;\n",
                      "the frost screen can be hidden from the debug menu"),
            TextPatch(_COAST_WATER, COAST_WATER_FREEZE_INIT, COAST_WATER_FREEZE_INIT_PATCHED,
                      "the water's kills freeze and shatter"),
            AppendPatch(_COAST_WATER, COAST_WATER_FREEZE, "the water's freeze-shatter death"),
            TextPatch(_COAST_WATER,
                      "\t\t\tif ( self isTouching(level.water[i]) )\n\t\t\t{\n\t\t\t\tself zombie_entered_water(level.water[i]);",
                      "\t\t\tif ( self codport_touching_water(level.water[i]) )\n\t\t\t{\n\t\t\t\tself zombie_entered_water(level.water[i]);",
                      "a zombie is in the sea only where its feet are"),
            TextPatch(_COAST_WATER,
                      "\t\t\tif ( self isTouching(level.water[i]) )\n\t\t\t{\n\t\t\t\tself thread water_damage_zombie();",
                      "\t\t\tif ( self codport_touching_water(level.water[i]) )\n\t\t\t{\n\t\t\t\tself thread water_damage_zombie();",
                      "a zombie stays in the sea only while its feet are"),
            AppendPatch(_COAST_WATER, COAST_WATER_FEET, "the water test at a zombie's feet"),
            TextPatch(_COAST_CLIENT, GEORGE_LIGHT_ANCHOR, GEORGE_LIGHT_REGISTER, "George's lamp callback and effects"),
            AppendPatch(_COAST_CLIENT, GEORGE_CLIENT, "George's lamp"),
            TextPatch(
                _COAST_SERVER,
                "\tmaps\\mp\\zombie_coast_flinger::init_flinger();\n",
                "\t// codport: init_flinger waits for spawning; threaded so it cannot block the init that enables it.\n"
                "\tlevel thread maps\\mp\\zombie_coast_flinger::init_flinger();\n",
                "the flinger's init no longer blocks the map's",
            ),
            # The flipper closes only once nothing is in its area. On Black Ops II an actor can stay there
            # for good -- a zombie held by the flipper's own path blocker, a V-R11 human hidden but not yet
            # dead -- and the flinger never reset (v115: "flinger got stuck"). After 10 seconds it closes.
            TextPatch(
                "maps/mp/zombie_coast_flinger.gsc",
                "\tarea_clear = false;\n\twhile ( !area_clear )\n\t{\n",
                "\tarea_clear = false;\n\tcodport_until = GetTime() + 10000;\n\twhile ( !area_clear )\n\t{\n"
                "\t\tif ( GetTime() > codport_until )\n\t\t{\n\t\t\treturn;\n\t\t}\n",
                "the flinger resets even with an actor stuck in its area",
            ),
            TextPatch(
                _COAST_SERVER,
                "\t// codport: removed maps\\mp\\_zombiemode_player_zipline::main() -- no script "
                "'maps/mp/_zombiemode_player_zipline' is available to a custom map -- it is not in Black Ops II's "
                "common or patch fastfiles\n\t// Black Ops II has no such function; calling it aborts the map load.\n",
                "\t// codport: Black Ops' zipline ride, ported onto a script_model (codport_ziplines).\n"
                "\tlevel thread codport_ziplines();\n",
                "ziplines",
            ),
            TextPatch(_COAST_SERVER, "\tmaps\\mp\\zombies\\_zm::init();\n",
                      "\tcodport_place_mule_kick();\n\tcodport_bo1_movement();\n\tmaps\\mp\\zombies\\_zm::init();\n",
                      "Mule Kick placed where Black Ops' update puts it"),
            AppendPatch(_COAST_SERVER, _COAST_MULE_KICK, "Mule Kick placement"),
            AppendPatch(_COAST_SERVER, _COAST_ZIPLINES, "zipline functions"),
            TextPatch(_COAST_ZIPLINE_CLIENT, _COAST_ZIPLINE_FOV_ANCHOR, _COAST_ZIPLINE_FOV,
                      "the zipline's narrowed view, on the rider's client"),
            # Black Ops' zombie_coast.gsc never runs zombie_coast_environmental::main() (the call is commented
            # out: its fxanims were the client's), so the server props start from the map's own main (v166:
            # flares still dark).
            TextPatch(_COAST_SERVER, "\tmaps\\mp\\zombies\\_zm::init();\n",
                      "\tmaps\\mp\\zombies\\_zm::init();\n\tmaps\\mp\\zombie_coast_environmental::codport_server_props();\n",
                      "the flares, lifeboats and crane hooks run by the server"),
            AppendPatch(_COAST_ENVIRONMENTAL, _COAST_SERVER_PROPS, "server flares and fxanim props"),
            # Black Ops II animates a client-side model only once its dobj exists (stock _fxanim.csc waits
            # waittill_dobj before useanimtree); Black Ops' fxanim_think did not, and the lifeboats hung still (v164).
            TextPatch(_COAST_CLIENT, "\tarray_thread(fxanims, ::fxanim_think);\n",
                      "\tarray_thread(fxanims, ::fxanim_think, localClientNum);\n",
                      "the lifeboats and crane hooks animate once their models exist"),
            TextPatch(_COAST_CLIENT, "\nfxanim_think()\n{\n",
                      "\nfxanim_think(localClientNum)\n{\n\tself waittill_dobj(localClientNum);\n",
                      "the lifeboats and crane hooks animate once their models exist"),
            TextPatch(_COAST_DIRECTOR,
                      "\t\t\t// codport: removed SetWaterSheeting() -- no script or builtin named 'SetWaterSheeting' "
                      "exists in Black Ops II\n\t\t\t// Black Ops II has no such function; calling it aborts the map load.\n",
                      "\t\t\t// codport: Black Ops' SetWaterSheeting( 1, 7.0 ), on the player's own client.\n"
                      '\t\t\tclientnotify( "codport_sheet_" + players[i] getentitynumber() );\n',
                      "George's wave sheets down the screens of players in the sea"),
            TextPatch(_COAST_CLIENT, "\tregister_clientflag_callbacks();\n",
                      "\tregister_clientflag_callbacks();\n\tlevel thread codport_water_sheeting();\n"
                      "\tlevel thread codport_vision_restore();\n",
                      "the client starts the water sheeting the server asks for"),
            AppendPatch(_COAST_CLIENT, _COAST_SHEETING_CLIENT, "water sheeting"),
            TextPatch(_COAST_CLIENT, _FROST_ANCHOR, _FROST_ANCHOR.replace("\tif ( set )", _FROST_GUARD + "\tif ( set )"),
                      "one client frost thread at a time"),
            TextPatch(_COAST_CLIENT, 'coast_water_frost_invade()\n{\n\tself endon("frost_retreat");\n',
                      'coast_water_frost_invade()\n{\n\tself endon("frost_retreat");\n\tself endon("coast_frost_state_change");\n',
                      "frost invade ends on a state change"),
            TextPatch(_COAST_CLIENT, 'coast_water_frost_retreat()\n{\n\tself endon("frost_invade");\n',
                      'coast_water_frost_retreat()\n{\n\tself endon("frost_invade");\n\tself endon("coast_frost_state_change");\n',
                      "frost retreat ends on a state change"),
            TextPatch(_COAST_WATER, "\tlevel thread check_player_freeze();\n}\n",
                      "\tcodport_frost_precache();\n\tlevel thread check_player_freeze();\n}\n",
                      "the frost overlay's stages are precached"),
            TextPatch(_COAST_WATER,
                      "\t\t\t\tself ClearClientFlag(level._CF_PLAYER_WATER_FROST);\n\t\t\t\tfrost = 0;\n",
                      "\t\t\t\tself ClearClientFlag(level._CF_PLAYER_WATER_FROST);\n"
                      "\t\t\t\tself thread codport_frost_overlay( 0 );\n\t\t\t\tfrost = 0;\n",
                      "the frost overlay eases out on leaving the water"),
            TextPatch(_COAST_WATER,
                      "\t\t\t\tself SetClientFlag(level._CF_PLAYER_WATER_FROST);\n\t\t\t\tfrost = 1;\n",
                      "\t\t\t\tself SetClientFlag(level._CF_PLAYER_WATER_FROST);\n"
                      "\t\t\t\tself thread codport_frost_overlay( 1 );\n\t\t\t\tfrost = 1;\n",
                      "the frost overlay creeps in while in the water"),
            TextPatch(_COAST_WATER, "\tself SetClientFlag(level._CF_PLAYER_WATER_FROST_REMOVE);\n",
                      "\tself SetClientFlag(level._CF_PLAYER_WATER_FROST_REMOVE);\n\tself codport_frost_overlay_clear();\n",
                      "a bled-out player's frost is cleared"),
            AppendPatch(_COAST_WATER, _COAST_FROST, "the frost overlay"),
            TextPatch(_COAST_WATER, "\tself EnableInvulnerability();\n\tself FreezeControls(true);\n",
                      "\tself EnableInvulnerability();\n\tself codport_ice_hold( 1 );\n",
                      "a frozen player is held in place but can look and knife (FreezeControls locks both on Black Ops II)"),
            TextPatch(_COAST_WATER, "\tself DisableInvulnerability();\n\tself FreezeControls(false);\n",
                      "\tself DisableInvulnerability();\n\tself codport_ice_hold( 0 );\n",
                      "a thawed player is let go"),
            TextPatch(_COAST_WATER, "\tself thread water_player_free(ice_trigger);\n",
                      "\tself thread water_player_free(ice_trigger);\n\tself thread codport_ice_knife_out( ice_trigger );\n",
                      "a frozen player knifes their way out"),
            AppendPatch(_COAST_WATER, _COAST_ICE, "the frozen player's hold, frost and knife-out"),
            TextPatch(_COAST_EGGS, '\t\t\ttrig_reached_light waittill("trigger", who);\n',
                      '\t\t\t// codport: polled, not the trigger notify (codport/gsc/map_patches.py).\n'
                      '\t\t\twho = codport_wait_human_in_light( trig_reached_light );\n',
                      "the egg's human is found in the light by polling"),
            AppendPatch(_COAST_EGGS, _COAST_HUMAN_IN_LIGHT, "the egg's human-in-the-light poll"),
            TextPatch(_COAST_EGGS, "\t\t\t\twho thread magic_bullet_shield();\n",
                      "\t\t\t\twho thread codport_egg_human_shield();\n",
                      "the rising human can be shot for the egg (Black Ops II blocks hurting allied AI)"),
            TextPatch(_COAST_EGGS, "\t\t\twho thread stop_magic_bullet_shield();\n",
                      "\t\t\twho notify( \"codport_egg_unshield\" );\n",
                      "the rising human's shield is dropped when it is taken"),
            AppendPatch(_COAST_EGGS, _COAST_EGG_SHIELD, "the rising human's shield"),
            TextPatch(_COAST_EGGS, "\tlevel notify(\"coast_easter_egg_achieved\");\n",
                      "\tlevel notify(\"coast_easter_egg_achieved\");\n\t// codport: remembered for George's reward (codport/gsc/map_patches.py).\n\tlevel.codport_coast_egg_done = true;\n",
                      "the finished egg is remembered for George's reward"),
            TextPatch(_COAST_SERVER, "\treturn maps\\mp\\zombies\\_zm::is_sidequest_previously_completed(\"COTD\");\n",
                      "\t// codport: Black Ops kept the finished egg in the players' stats; the sidequest cannot be\n\t// registered on Black Ops II, so this game's finished egg counts (v88: \"you don't get the dg2\").\n\t// Its last step's flag counts too: a menu that skips the steps sets them, not the notify (v104).\n\t// `codport_cotd_egg 1` counts it as done, for testing George's reward.\n\tif ( GetDvarInt( \"codport_cotd_egg\" ) == 1 )\n\t\treturn true;\n\tif ( isdefined( level.flag ) && ( is_true( level.flag[\"dmf\"] ) || is_true( level.flag[\"sdm\"] ) ) )\n\t\treturn true;\n\treturn is_true( level.codport_coast_egg_done ) || maps\\mp\\zombies\\_zm::is_sidequest_previously_completed(\"COTD\");\n",
                      "George drops the Wunder Waffe once the egg is done this game"),
            # The egg's four power sources ("Holy Grenade" step): Black Ops takes only a grenade's damage on
            # their trigger volumes. Easier by the user's call (2026-09-29): any explosive -- grenade, launcher,
            # rocket -- and any explosion within 150 units counts.
            TextPatch(_COAST_EGGS,
                      "\t\tif ( is_player_valid(e_attacker) && ( i_dmg_type == level.trials[0] || i_dmg_type == level.trials[1] ) )\n",
                      "\t\tif ( is_player_valid(e_attacker) && ( i_dmg_type == level.trials[0] || i_dmg_type == level.trials[1] || codport_is_explosive_mod(i_dmg_type) ) )\n",
                      "any explosive destroys an egg power source"),
            TextPatch(_COAST_EGGS, "\tself._source_damaged = false;\n\twhile ( !self._source_damaged )\n",
                      "\tself._source_damaged = false;\n\tself thread codport_explosion_near(200);\n"
                      "\tlevel thread codport_explosive_watch();\n\twhile ( !self._source_damaged )\n",
                      "an explosion near an egg power source counts"),
            AppendPatch(_COAST_EGGS, _EXPLOSIVE_NEAR, "explosions near the egg's power sources"),
            # A client notify is a system state: of several in one frame only the last arrives (runtime rule,
            # bo2-zombies-runtime-rules), and power-on sends several. The lighthouse's "LHL" was sometimes the
            # one lost and its light never came on (user, v131). Sent again, spaced; every client thread
            # waiting for it waits once, so a repeat is ignored.
            TextPatch(_COAST_LIGHTHOUSE, '\tlevel waittill("power_on");\n\tclientnotify("LHL");\n',
                      '\tlevel waittill("power_on");\n\tclientnotify("LHL");\n'
                      '\tlevel thread codport_resend_clientnotify("LHL", 4);\n',
                      "the lighthouse light comes on with the power every time"),
            # The same for the spotlight's turn onto Pack-a-Punch's new spot: lost, the beam searched on while the
            # machine stood elsewhere ("lighthouse light ... inconsistent when PAP is active", v175 list). The
            # client's handlers loop, so a repeat only turns the beam where it already points.
            TextPatch(_COAST_LIGHTHOUSE, "\tclientnotify(new_spot.script_string);\n",
                      "\tclientnotify(new_spot.script_string);\n"
                      "\tlevel thread codport_resend_clientnotify(new_spot.script_string, 4);\n",
                      "the lighthouse beam turns onto Pack-a-Punch every time"),
            TextPatch(_COAST_LIGHTHOUSE, '\tclientnotify ("PPH");\n',
                      '\tclientnotify ("PPH");\n\tlevel thread codport_resend_clientnotify("PPH", 2);\n',
                      "the lighthouse beam goes back to searching every time"),
            AppendPatch(_COAST_LIGHTHOUSE, _RESEND_CLIENTNOTIFY, "a client notify sent again, spaced"),
            # Black Ops' tracking left a damaged zombie alone (health != zombie_health), so one hurt and lost
            # far away stayed there and the round stalled -- a known Black Ops bug, not carried (user,
            # 2026-09-29). The health test was also all that kept George out: Black Ops told him apart
            # by animname, the port's George keeps the zombie animname and is marked is_director.
            TextPatch(_COAST_DISTANCE, "\t\tif ( self.health != level.zombie_health )\n\t\t{\n\t\t\treturn;\n\t\t}\n",
                      "\t\t// codport: a damaged zombie respawns too; George never (codport/gsc/map_patches.py).\n"
                      "\t\tif ( is_true( self.is_director ) || is_true( self.codport_leaving ) )\n\t\t{\n\t\t\treturn;\n\t\t}\n",
                      "a damaged zombie far from everyone respawns like any other"),
            TextPatch(_COAST_HUMANGUN, "\t\tself SetGoalPos(self humangun_zombie_get_destination_point_origin());\n",
                      "\t\tself SetGoalPos(self humangun_zombie_get_destination_point_origin());\n\t\tself thread codport_human_escape_assist();\n",
                      "the egg's human is carried up to the light when its path fails"),
            AppendPatch(_COAST_HUMANGUN, _COAST_HUMAN_ASSIST, "the egg's human escape assist"),
            # Black Ops' set_zombie_run_cycle read the human's own sprint (level.scr_anim["human_zombie"],
            # ai_zombie_humangun_run_a/b); Black Ops II's picks its zombie sprint whatever the animname,
            # so the V-R11's humans ran as zombies (v108). Their run is the map's own state.
            TextPatch(_COAST_HUMANGUN, "\t\tmaps\\mp\\zombies\\_zm_utility::set_zombie_run_cycle(\"sprint\");\n",
                      "\t\tmaps\\mp\\zombies\\_zm_utility::set_zombie_run_cycle(\"sprint\");\n"
                      "\t\tself maps\\mp\\zombie_coast_cave_slide::codport_set_run_anim( \"sprint\" + randomintrange( 1, 7 ) );\n",
                      "the V-R11's humans run as humans"),
        ],
        rewrites=[
            # The rider others see on a zipline or the flinger is a client model linked to the player, and its
            # gun a second client model linked to that one's hand: linked twice, the gun is placed from where
            # its parent was a frame before and trailed behind the rider (v162: "on the zip line the guns
            # were traveling behind them"). The gun is attached to the fake rider instead -- one model, no lag
            # -- and the separate one (still deleted at the end) is hidden.
            RegexPatch(FAKE_WEAPON_LINK, FAKE_WEAPON_ATTACH, "the fake rider holds its gun, attached"),
        ],
        entities=[coast_zipline_paths, coast_server_props],
    ),
}
