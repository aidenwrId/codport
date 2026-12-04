# Black Ops II campaign levels as multiplayer maps

`codport convert <folder with la_2.ff> --profile multiplayer --project <dir>` turns a Black Ops II campaign level
into a Plutonium multiplayer usermap. The GUI does the same: pick the fastfile, and a campaign level is detected
and set to the multiplayer profile.

## Input

* The **PC** fastfile. Its header is `TAff0100`, version 147 (the same as the game's own `zone/all/*.ff`). Xbox 360
  fastfiles (`TAffx100`, version 146, big-endian) cannot be read by any tool codport drives.
* Its `en_<map>.ff` from `zone/english` beside it, for the level's strings.

## What happens

| Stage | Campaign-specific handling |
|---|---|
| Detect | Known by name (`BO2_CAMPAIGN_LEVELS`): angola, monsoon, afghanistan, nicaragua, pakistan, karma, panama, yemen, blackout, la_1/la_1b/la_2, haiti |
| Extract | The world Unlinker fork dumps the level's world (GfxWorld, clipMap, ComWorld, entities) as a world package |
| World | Rebuilt by the world compiler. A Black Ops II world's vertex stream is blocks of 36-byte packed vertices, each surface's block at its own byte offset (`vertexDataOffset0`); the world Unlinker now also dumps the raw stream and `codport.formats.t6_world_vertices` decodes it surface by surface (read as one array, a third of every Black Ops II world's vertices were garbage -- stock zm_nuked too -- and la_2's world shrank to 91 triangles). Any vertex still at a non-finite position is left out: one NaN makes the world glTF unreadable |
| Spawns | A level has one `info_player_start`. `codport.bo2.mp_spawns` plans multiplayer spawns over the AI path nodes: the densest fighting area (radius 3,072) becomes the arena, 24 free-for-all/team spawns are spread over it (farthest-point, 160+ units apart, facing the middle), and the two ends farthest apart get 6 team starts each. The compiler writes them as `mp_tdm_spawn`, `mp_dm_spawn`, `mp_dom_spawn` and every mode's start spawns |
| Entities | AI actors are dropped. Vehicles whose type no multiplayer zone holds become `script_origin` anchors (a missing vehicle type crashes at spawn). Path nodes are kept for bots |
| Scripts | A campaign level's scripts are campaign logic, and Black Ops II ships them as bytecode. The map gets the standard multiplayer scripts instead, in the shape of every stock map's (`mp_raid`): `_load::main`, the effects and ambience entry points, the minimap when one is built, and on the client `waitforclient( 0 )` |
| Audit | The engine-limit checks (`codport.validate.engine_limits`) run on every build |

## Loading it

Install the usermap (`codport install`, or copy `bo2/zone_out/<map>/` and `bo2/zone_raw/<map>/images/` into
`%LOCALAPPDATA%\Plutonium\storage\t6\usermaps\<map>\`), start a Plutonium multiplayer private match, and in the
console: `map <map>` (for la_2: `map la_2`).

## Not carried (yet)

* Campaign effects: the fx converter reads Black Ops' fx format; 312 of la_2's effects were read but not converted.
  Ambient effects are placed by the campaign's scripts, which do not carry over either.
* A minimap: campaign levels have no compass image.
* Out-of-bounds: a level is far larger than the spawn arena. Nothing stops a player leaving it.
