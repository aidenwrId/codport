# George Romero (zombie_coast) - code and known issues, 2026-10-03

## Files in this folder
| File | What it is |
|---|---|
| bo1_original_zombiemode_ai_director.gsc | Black Ops 1 original: George's whole server AI (2,945 lines) |
| bo1_original_zombie_coast_ai_director.gsc | Black Ops 1 original: Call of the Dead's map-specific George code (water, rise, leave) |
| bo1_original_zombiemode_ai_director.csc | Black Ops 1 original: George's client script (lamp/eye FX, screen shake) |
| bo2_port_george_current.gsc | The port's George, exactly as running now (the hotpatch versions: wall guard, logger, etc.) |
| bo2_port_george_init.gsc | The port's George settings (damage cap, ground-hit numbers) |
| bo2_port_zombie_coast_ai_director.gsc | The port's converted copy of the BO1 map-specific George file |
| zombie_director_romero.gsc / .csc | BO2 aitype (how the engine spawns him) |
| c_zom_george_romero_light.gsc / .csc | BO2 character (his model / lamp model) |

The port does not run BO1's director AI directly: Black Ops II has no director AI, so it is rebuilt
as codport_george_* functions on Black Ops II's zombie AI, with his own animations on a boss state machine.

## Open issues
1. **Walks through solids** (walls, rocks, railings, banisters, stairs, windows). In progress.
   - Cause found: the map's walls came over intact (11,553 of 11,556 brushes), but props (railings, rocks)
     only block bullets, as in BO1. BO1 George never left his path network; the BO2 one does
     (direct chase, player pushes, animation root motion).
   - Current fix under test: every frame a player-sized trace of his last step; blocked -> snapped back.
2. **Crash while loading** (21:05 tonight, access violation, no script error). Unknown if the patch did it.
3. **Stuck in the floor after rising from the water** - fixed in the latest patch (guard paused during rise).
4. **Players can push him** - BO2 actors have no "unpushable"; the wall guard is the counter.
5. **Lamp / eye glow and his textures look wrong** - not investigated yet (needs a description or capture).
6. **Debug spam** - "george guard" messages only appear with codport_debug_george set; turn it off for normal play.

## Known limits of the wall guard (for the collision work)
- After a rise, sink, traversal or water spell, his landing spot becomes the new baseline without being validated.
- The guard is paused for all water movement and the whole departure walk, so those are unprotected.
- A player-hull trace is not proof of what blocks an actor; AI collision still has to be measured.
- Damage cap is bypassable (traps, undefined attacker, large hits): keep those on the test list.

## Crash comparison method
- Alternate george_and_flares / flares_only over repeated loads, same conditions; label each dump with its version.
- George fails + flares-only passes: George's patch is implicated (maybe via interaction), function not yet known.
- Both crash: inconclusive; flares-only still runs the build's own George code.

## Fixed and confirmed by testing
- No longer runs through the player (player collision held on while on land).
- Light slam no longer carries him through the player (holds in place).
- Scream when shot in water, lamp FX on the server, docile loop sound.

## Still to move from hotpatch into the next build
- Wall guard, logger (debug only), hold fix, rise pause, setpiece flag.
