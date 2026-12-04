"""
A Black Ops map's own zombies, as Black Ops II zombie types, and the spawners that raise them.

**Types.** A Black Ops II zombie is an aitype that names an animtree and an animation state
machine, and a character that sets its models. Black Ops' zombie aitypes have
`self.animTree = ""` and no state machine: Black Ops drove zombie animation from script. So each
of the map's zombie aitypes is rewritten as a Black Ops II one that keeps the map's own
character and health and runs on stock zm_nuked's `zm_nuked_basic` tree and state machine -- the
same pairing stock zm_nuked's `zm_nuked_basic_01` makes with its hazmat character. The anim
references are stock's own list (decompiled from the donor's aitype): the tree names eighteen
animations zm_nuked does not ship, and one reference is spelled differently from the tree
(`..._walk_alta`), which the state machine rejects if the tree's spelling is shipped.

What this assumes: that the map's bodies share zm_nuked's zombie skeleton. Measured true for
zombie_coast (c_zom_soldier_body and c_zom_dlc0_zom_haz_body1 have the same 73 bones by name);
not checked for other maps.

Black Ops' client character registers gibs in a list matched by callback; Black Ops II keys gibs
by body model and expects `main`/`precache`. The gib models and tags are the map's own.

**Spawners.** Black Ops puts an actor spawner in every zone and spawns zombies where the spawner
stands; Black Ops II keeps a few global actor spawners (`script_noteworthy zombie_spawner`) and
spawns at *location* structs a zone targets (`riser_location`, `faller_location`, or in place).
Measured on zombie_coast (2026-09-17/18): with no actor spawner `level.zombie_spawners` is empty
and nothing spawns; risers at spawner positions walked to a window and targeted nobody, because
Black Ops II sends a zombie straight for the player only when its location's `script_string` is
`find_flesh`. So:

* the zone's struct copies of Black Ops' riser and faller spawners are removed;
* Black Ops' rise points (`<zone>_spawners_rise`) become `riser_location`s of their zone, with
  `find_flesh` where Black Ops said so and none where it said `riser_door` (those go to a window,
  as in Black Ops); the rise effect falls back to the default dirt rise;
* its fall points (`<zone>_spawners_fall`) become `faller_location`s -- Black Ops II's
  `_zm_ai_faller` is the same hang-swipe-drop sequence as Black Ops' own;
* one actor spawner per zombie type is added, with stock zm_nuked's spawner keys.

**Bosses.** Black Ops' director (zombie_coast's George Romero) spawns from its own spawner,
`boss_zombie_spawner`, outside every zone's spawner group. His aitype is a zombie one too, and
his body carries all 73 zm_nuked zombie bones by name (plus 27 face and ponytail bones), so he
runs on the same tree and state machine. He does not gib, so he has no gib table. His spawner stays
where Black Ops put it, as an actor spawner of his own type and *not* a `zombie_spawner`: the round
logic must never raise him as an ordinary zombie. `codport.gsc.director` drives him.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.codir.common import Transform, Vec3
from codport.codir.entity import CodirEntity, EntityRole

TREE = "zm_nuked_basic"
STOCK_AITYPE = "zm_nuked_basic_01"
ADDED = "codport_zombies"

SPAWNER_KEYS: dict[str, str] = {
    "script_noteworthy": "zombie_spawner",
    "spawnflags": "3",
    "count": "9999",
    "script_forcespawn": "1",
    "script_disable_bleeder": "1",
}


@dataclass
class ZombieType:
    aitype: str
    character: str
    health: int
    body: str
    gibs: list[tuple[str, str]]
    bodies: list[str] = field(default_factory=list)
    """Every body the character can pick; empty means just `body`."""


def _script(package: Any, name: str) -> str:
    script = getattr(package, "scripts", {}).get(name)
    return (getattr(script, "source", "") or "") if script is not None else ""


def _server_bodies_and_gibs(package: Any, character: str) -> tuple[list[str], list[tuple[str, str]]]:
    """A World at War character's bodies (`setModelFromArray( <xmodelalias>::main() )` or `setModel`) and gibs."""
    server = _script(package, f"character/{character}.gsc")
    gibs = re.findall(r'self\.(gibSpawn\d|gibSpawnTag\d)\s*=\s*"([^"]+)"', server)
    alias = re.search(r"setModelFromArray\(\s*xmodelalias\\(\w+)::main\(\)", server, re.I)
    if alias is not None:
        bodies = re.findall(r'"([^"]+)"', _script(package, f"xmodelalias/{alias.group(1)}.gsc"))
    else:
        bodies = re.findall(r'setModel\(\s*"([^"]+)"', server, re.I)[:1]
    return list(dict.fromkeys(bodies)), gibs


def _client_bodies(package: Any, client: str) -> list[str]:
    """
    The bodies a client character's gib table is for.

    Black Ops' own characters test `self.model == "<body>"`. The World at War characters Black Ops
    carried (zombie_cod5_prototype's c_ger_honorguard_zt, 2026-09-27) instead match any model of an
    xmodelalias list in `matches_me()`; left unrecognised, the type was not rebuilt and the Black Ops
    client character, which has no `main`, shipped as it was: `Unresolved external : "main" with 0
    parameters in "character/clientscripts/c_ger_honorguard_zt.csc"`.
    """
    literal = re.search(r'self\.model\s*==\s*"([^"]+)"', client)
    if literal is not None:
        return [literal.group(1)]
    alias = re.search(r"matches_me\(\)\s*\{.*?xmodelalias\\(\w+)::main\(\)", client, re.S)
    if alias is None:
        return []
    models = re.findall(r'"([^"]+)"', _script(package, f"xmodelalias/{alias.group(1)}.gsc"))
    return list(dict.fromkeys(models))


#: Black Ops' director spawners (maps/_zombiemode_ai_director: GetEntArray( "boss_zombie_spawner", ... )).
BOSS_SPAWNER = "boss_zombie_spawner"


def boss_aitypes(entities: Iterable[CodirEntity]) -> set[str]:
    """The aitypes of Black Ops' boss spawners, which stand outside the zones' spawner groups."""
    out: set[str] = set()
    for e in entities:
        source = e.keys.get("codport_source_classname", "") or (e.classname if e.classname.startswith("actor_") else "")
        if source.startswith("actor_") and e.targetname == BOSS_SPAWNER:
            out.add(source[len("actor_"):])
    return out


def zombie_types(package: Any, aitypes: Iterable[str], bosses: Iterable[str] = ()) -> tuple[list[ZombieType], dict[str, str]]:
    """The map's zombie aitypes that can be rewritten, and why any cannot. Bosses need no gib table."""
    types: list[ZombieType] = []
    problems: dict[str, str] = {}
    bosses = set(bosses)
    for aitype in sorted(set(aitypes) | bosses):
        source = _script(package, f"aitype/{aitype}.gsc")
        if not source:
            problems[aitype] = "its aitype script is not in the map"
            continue
        # World at War's zombies are `human` aitypes its spawners' `zombie_spawner` turns into zombies,
        # named for it (axis_zombie_ger_ber_sshonor); Black Ops' say `zombie` outright.
        waw_zombie = "zombie" in aitype.lower() and re.search(r'self\.type\s*=\s*"human"', source)
        if not re.search(r'self\.type\s*=\s*"zombie"', source) and not waw_zombie:
            problems[aitype] = "it is not a zombie aitype"
            continue
        character = re.search(r"character\\(\w+)::main\(\)", source)
        health = re.search(r"self\.health\s*=\s*(\d+)", source)
        if character is None:
            problems[aitype] = "its aitype names no character"
            continue
        client = _script(package, f"character/clientscripts/{character.group(1)}.csc")
        bodies = _client_bodies(package, client)
        gibs = re.findall(r'gib_spawn\.(gibSpawn\d|gibSpawnTag\d)\s*=\s*"([^"]+)"', client)
        if not client:
            # World at War has no client characters: the gib table and the bodies are the server's.
            bodies, gibs = _server_bodies_and_gibs(package, character.group(1))
        if aitype in bosses and (not bodies or not gibs):
            server = _script(package, f"character/{character.group(1)}.gsc")
            model = re.search(r'setModel\(\s*"([^"]+)"', server, re.I)
            if not server or model is None:
                problems[aitype] = f"its character script {character.group(1)} sets no model"
                continue
            types.append(ZombieType(aitype, character.group(1), int(health.group(1)) if health else 150,
                                    model.group(1), []))
            continue
        if not bodies or not gibs:
            problems[aitype] = f"its client character {character.group(1)} has no gib table to carry"
            continue
        if not _script(package, f"character/{character.group(1)}.gsc"):
            problems[aitype] = f"its character script {character.group(1)} is not in the map"
            continue
        types.append(ZombieType(aitype, character.group(1), int(health.group(1)) if health else 150,
                                bodies[0], gibs, bodies if len(bodies) > 1 else []))
    return types, problems


# ---------------------------------------------------------------------------
# scripts
# ---------------------------------------------------------------------------


def stock_anim_references(gsc_tool: Path, runner: Any, donor: Path) -> str | None:
    """The body of stock `reference_anims_from_animtree()`, decompiled from the donor's aitype."""
    compiled = Path(donor) / "aitype" / f"{STOCK_AITYPE}.gsc"
    if not compiled.is_file() or gsc_tool is None or not Path(gsc_tool).is_file():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copy2(compiled, work / compiled.name)
        runner.run([gsc_tool, "-m", "decomp", "-g", "t6", "-s", "pc", compiled.name],
                   cwd=work, timeout=120, label="decompile_stock_aitype")
        out = next(iter(work.rglob(f"decompiled/**/{compiled.name}")), None)
        if out is None:
            return None
        text = out.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"reference_anims_from_animtree\(\)\s*\{(.*?)\n\}", text, re.S)
    if match is None or match.group(1).count("dummy_anim_ref = %") < 100:
        return None
    return match.group(1)


def tree_references(atr: str) -> str:
    """
    The body of `reference_anims_from_animtree()` for a tree: one `%anim` reference per animation.

    Black Ops II builds a script animtree from the animations compiled scripts reference with `%`,
    not from the `.atr`: stock zm_nuked's aitype references exactly its tree's 272 animations. An
    animation a state names that no script references is not in the tree, and the map fails to load
    with `BG_AnimStateDef_Parse: state 'zm_idle' has subState with anim 'ai_zombie_boss_idle_a_coast'
    that was not found in its animtree` (zombie_coast v54, 2026-09-25: the boss's aitype carried the
    stock references only).
    """
    from codport.bo2.carried_animtrees import tree_leaves

    seen: dict[str, str] = {}
    for _, name in tree_leaves(atr):
        seen.setdefault(name.lower(), name)
    return "".join(f"\n    dummy_anim_ref = %{name};" for name in seen.values())


def server_aitype(t: ZombieType, anim_refs: str, tree: str = TREE) -> str:
    """The aitype; a boss on his own tree (`codport.bo2.boss_tree`) is marked for his script."""
    marker = "\n    self.codport_boss_tree = 1;" if tree != TREE else ""
    return f"""// codport: Black Ops II aitype for the map's {t.aitype}: its own character on the
// {tree} animtree and state machine. See codport/bo2/zombies_ai.py.
#include codescripts\\character;
#include character\\{t.character};

#using_animtree( "{tree}" );

reference_anims_from_animtree()
{{{anim_refs}
}}

main()
{{
    self.accuracy = 1;
    self.animstatedef = "{tree}.asd";
    self.animtree = "{tree}.atr";{marker}
    self.csvinclude = "";
    self.demolockonhighlightdistance = 100;
    self.demolockonviewheightoffset1 = 60;
    self.demolockonviewheightoffset2 = 30;
    self.demolockonviewpitchmax1 = 60;
    self.demolockonviewpitchmax2 = 60;
    self.demolockonviewpitchmin1 = -15;
    self.demolockonviewpitchmin2 = -5;
    self.footstepfxtable = "";
    self.footstepprepend = "";
    self.footstepscriptcallback = 0;
    self.grenadeammo = 0;
    self.grenadeweapon = "";
    self.health = {t.health};
    self.precachescript = "";
    self.secondaryweapon = "";
    self.sidearm = "";
    self.subclass = "regular";
    self.team = "axis";
    self.type = "zombie";
    self.weapon = "";
    self setengagementmindist( 0.0, 0.0 );
    self setengagementmaxdist( 100.0, 300.0 );
    character\\{t.character}::main();
    self setcharacterindex( 0 );
}}

spawner()
{{
    self setspawnerteam( "axis" );
}}

precache( ai_index )
{{
    level thread reference_anims_from_animtree();
    precacheanimstatedef( ai_index, #animtree, "{tree}" );
    character\\{t.character}::precache();
}}
"""


def client_aitype(t: ZombieType, tree: str = TREE) -> str:
    return f"""// codport: Black Ops II client aitype for the map's {t.aitype}.
#include character\\clientscripts\\{t.character};

main()
{{
    character\\clientscripts\\{t.character}::main();
    self._aitype = "{t.aitype}";
}}

#using_animtree( "{tree}" );

precache( ai_index )
{{
    character\\clientscripts\\{t.character}::precache();
    usefootsteptable( ai_index, "default_ai" );
    precacheanimstatedef( ai_index, #animtree, "{tree}" );
    setdemolockonvalues( ai_index, 100, 60, -15, 60, 30, -5, 60 );
}}
"""


def client_character(t: ZombieType) -> str:
    if not t.gibs:
        return f"""// codport: Black Ops II client character for the map's {t.character}, which does not gib.
main()
{{
}}

precache()
{{
}}
"""
    gibs = "\n".join(f'    gib_spawn.{k.lower()} = "{v}";' for k, v in t.gibs)
    bodies = t.bodies or [t.body]
    lookup = f'"{t.body}"' if len(bodies) == 1 else "self.model"
    registered = "\n".join(f'    level._gibbing_actor_models["{b}"] = gib_spawn;' for b in bodies)
    return f"""// codport: Black Ops II client character for the map's {t.character}. Black Ops registered
// gibs in a list matched by callback; Black Ops II keys them by body model. The gib models and
// tags are the map's own.
main()
{{
    self._gib_def = level._gibbing_actor_models[{lookup}];
}}

precache()
{{
    register_gibs();
}}

register_gibs()
{{
    if ( !isdefined( level._gibbing_actor_models ) )
        level._gibbing_actor_models = [];

    gib_spawn = spawnstruct();
{gibs}
{registered}
}}
"""


def tree_animations(donor: Path) -> set[str]:
    """Every animation the stock tree and state machine name."""
    names: set[str] = set()
    for rel in (f"animtrees/{TREE}.atr", f"animstatedefs/{TREE}.asd"):
        path = Path(donor) / rel
        if path.is_file():
            names |= set(re.findall(r"\b((?:ai|ch)_\w+)\b", path.read_text(encoding="utf-8", errors="replace")))
    return names


def donor_animations(donor: Path, wanted: Iterable[str]) -> list[str]:
    """The wanted animations the donor has, spelled as the donor spells them."""
    have = {p.stem.lower(): p.stem for p in (Path(donor) / "xanim").glob("*.cpxa")}
    return sorted({have[n.lower()] for n in wanted if n.lower() in have})


# ---------------------------------------------------------------------------
# entities
# ---------------------------------------------------------------------------


@dataclass
class SpawnResult:
    entities: list[CodirEntity]
    aitypes: list[str] = field(default_factory=list)
    """Zombie aitypes the zone locations were built for."""
    removed_copies: int = 0
    risers: int = 0
    fallers: int = 0
    dogs: int = 0
    """Dog points (`<zone>_spawners_dog`) carried as the zone's `dog_location`s."""
    in_place: int = 0
    spawners: int = 0
    bosses: int = 0


def location_aitypes(entities: Iterable[CodirEntity], zone_groups: set[str]) -> set[str]:
    """The aitypes of the Black Ops spawners that stood in a zone's spawner group."""
    out: set[str] = set()
    for e in entities:
        source = e.keys.get("codport_source_classname", "") or (e.classname if e.classname.startswith("actor_") else "")
        if source.startswith("actor_") and e.targetname in zone_groups:
            out.add(source[len("actor_"):])
    return out


def zone_groups(entities: Iterable[CodirEntity]) -> set[str]:
    """
    The spawner groups zone volumes name. Black Ops marks a zone volume `player_volume`; World at War's
    (Der Riese's zone manager, which custom maps carry) is any info_volume whose target is a group of
    actor spawners, with no mark (Five Nights, 2026-10-04: 9 volumes, 11 spawners, no zombies planned).
    """
    entities = list(entities)
    spawner_groups = {
        e.targetname for e in entities if e.targetname and (
            e.keys.get("codport_source_classname", "") or e.classname).startswith("actor_")
    }
    return {e.target for e in entities if e.role is EntityRole.INFO_VOLUME and e.target and (
        e.keys.get("script_noteworthy") == "player_volume"
        or (not e.keys.get("script_noteworthy") and e.target in spawner_groups))}


def restructure_spawns(entities: Iterable[CodirEntity], aitypes: Iterable[str],
                       bosses: Iterable[str] = ()) -> SpawnResult:
    """Black Ops' spawners and rise points as Black Ops II spawn locations, plus actor spawners."""
    bosses = set(bosses)
    ents = []
    for e in entities:
        if e.keys.get(ADDED) == "spawner":
            continue
        source = e.keys.get("codport_source_classname", "")
        if e.targetname == BOSS_SPAWNER and source.startswith("actor_") and source[len("actor_"):] in bosses:
            # The boss stays an actor spawner of his own type, where Black Ops put him; never a
            # zombie_spawner (see the module notes).
            keys = {k: v for k, v in e.keys.items() if k != "codport_source_classname"}
            keys.update(classname=source, spawnflags="1", count="999", script_forcespawn="1")
            e = CodirEntity(classname=source, role=EntityRole.ENEMY_SPAWNER, transform=e.transform, keys=keys)
        ents.append(e)
    groups = zone_groups(ents)
    result = SpawnResult(entities=[], aitypes=sorted(set(aitypes)))
    keep: list[CodirEntity] = []
    anchor: CodirEntity | None = None
    for e in ents:
        is_copy = e.classname == "script_struct" and e.keys.get("codport_source_classname", "").startswith("actor_")
        if is_copy and e.targetname in groups:
            kind = e.keys.get("script_string", "")
            if kind in ("riser", "faller"):
                result.removed_copies += 1
                continue
            e.keys["script_noteworthy"] = "zombie_spawner"
            result.in_place += 1
            # Where the spawner stands does not matter -- do_zombie_spawn moves every zombie to
            # its location -- but it must be inside the level: beside a start-zone location.
            starts = e.targetname == "start_zone_spawners"
            if anchor is None or (starts and anchor.targetname != "start_zone_spawners"):
                anchor = e
        # Black Ops' dog points (`<zone>_spawners_dog`) are its zone's dog_locations too. Black Ops II builds
        # level.enemy_dog_locations from them, and a solo player's Quick Revive sends every zombie to one away
        # from the player (_zm::default_find_exit_point, Black Ops' find_exit_point): with none, the zombies
        # stood where they were and walked back at the downed player (tester list, 2026-11).
        for suffix, kind in (("_rise", "riser_location"), ("_fall", "faller_location"), ("_dog", "dog_location")):
            name = e.targetname
            if name.endswith("_spawners" + suffix) and name[:-len(suffix)] in groups:
                e.keys["codport_source_targetname"] = f"{name}|{e.keys.get('script_noteworthy', '')}|{e.keys.get('script_string', '')}"
                finds = kind == "faller_location" or (kind == "riser_location" and e.keys.get("script_noteworthy") == "find_flesh")
                e.keys["targetname"] = name[:-len(suffix)]
                e.keys["script_noteworthy"] = kind
                e.keys.pop("script_parameters", None)
                if finds:
                    e.keys["script_string"] = "find_flesh"
                else:
                    e.keys.pop("script_string", None)
                if kind == "riser_location":
                    result.risers += 1
                elif kind == "dog_location":
                    result.dogs += 1
                else:
                    result.fallers += 1
                break
        keep.append(e)

    if anchor is None:
        anchor = next((e for e in keep if e.targetname in groups and e.classname == "script_struct"), None)
    if anchor is not None:
        o = anchor.transform.origin
        for i, aitype in enumerate(result.aitypes):
            keys = dict(SPAWNER_KEYS, classname=f"actor_{aitype}")
            keys[ADDED] = "spawner"
            keep.append(CodirEntity(
                classname=f"actor_{aitype}", role=EntityRole.ENEMY_SPAWNER,
                transform=Transform(origin=Vec3(o.x + 32.0 * (i + 1), o.y, o.z), angles=Vec3()),
                keys=keys,
            ))
            result.spawners += 1
    result.bosses = sum(1 for e in keep if e.targetname == BOSS_SPAWNER and e.classname.startswith("actor_"))
    result.entities = keep
    return result
