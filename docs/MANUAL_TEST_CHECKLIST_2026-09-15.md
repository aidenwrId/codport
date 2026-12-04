# Manual test checklist — mp_nuked, mp_area51, mp_kowloon, zombie_coast (2026-09-15, 19:15)

Nothing here was run in the game by the porting session. Everything below is for you to check by hand.

**Installed now (game closed; every installed file matches its audited build):**

| Map | Build | Bytes | SHA-256 starts |
|---|---|---|---|
| mp_nuked | v28 (`Documents/codport/mp_nuked_bo2_v28`) | 10,396,992 | `96b09a00210e` |
| mp_area51 | v29 (`projects/mp_area51_v29`) | 13,889,280 | `b61107e61792` |
| mp_kowloon | v3 (`Documents/codport/mp_kowloon_bo2_v3`) | 12,251,264 | `bd2d74fd3b54` |
| zombie_coast | v32 (`Documents/codport/zombie_coast_bo2_v32`) | 19,533,568 | `f14c714f9397` |

## What changed since the builds that crashed

- **The instant crash (nuked, area51, kowloon).** Each map had one decal material sitting in a draw
  bucket its shader set has no pass for: broken glass on area51, a truck decal on nuked, graffiti on
  kowloon. The renderer had nothing to draw it with and the game quit with no error. The converter now
  takes the missing pass list from the same decal shaders Black Ops II ships, and a new check refuses
  to build any map with this problem (324 / 486 / 459 / 400 materials checked per map).
- **The white, colourless world.** The fog I added two builds ago was far too strong. Fog is off again.
- **Black bushes and hedges.** I had removed each map's ambient light. It is back (nuked 0.08,
  area51 0.20, kowloon 0.40, coast 0.16). The extra sky brightness that washed out v25 stays off.
- **mp_kowloon would not build at all** until now: one model (an interrogation chair) has two root
  bones, which Black Ops II refuses. The converter now joins them without moving any bone.
- **zombie_coast script errors** — three separate ones, each fixed in turn: the three stock zombies
  scripts every map carries, then the updated copies of them, then `check_point_in_active_zone`, which
  is Black Ops II's `check_point_in_enabled_zone`. Every script call the map loads now resolves
  (168 scripts checked, nothing beyond what stock Nuketown zombies itself has).

## 1. Does it load (each map)

Start Plutonium with the **codport maps** mod, then:

- [ ] `/devmap mp_nuked` loads and you can move.
- [ ] `/devmap mp_area51`.
- [ ] `/devmap mp_kowloon`.
- [ ] Zombies: `/devmap zombie_coast`.

If any map still quits instantly, tell me which, and send the newest `.txt` and `.dmp` from
`%LOCALAPPDATA%\Plutonium\crashdumps\` plus `%LOCALAPPDATA%\Plutonium\storage\t6\main\console_mp.log`.

## 2. Look and feel (multiplayer maps)

- [ ] Not washed out to white any more; colours look like the original map.
- [ ] Bushes, hedges and trees are not solid black.
- [ ] Footsteps sound on ground, carpet and metal; movement doesn't feel like gliding.
- [ ] Bullets stop at the ground, walls and props, with impact effects.
- [ ] Doors, crates, barrels and vans block you and your bullets.
- [ ] In Team Deathmatch: no bomb stacks, suitcase bombs, supply crates or flags standing around.
- [ ] You can mantle where the original map allowed it.

## 3. Zombies (zombie_coast)

- [ ] It loads past the script errors.
- [ ] You spawn with the M1911; knife and grenade work.
- [ ] Zombies spawn and attack.
- [ ] If it stops, send the exact error text and `console_zm.log`.

Expected, not a surprise: Call of the Dead's own weapons, perks, power and doors still depend on
unconverted Black Ops content.

## 4. The crash after walking near lots of objects — still unsolved

This one is not fixed. The dump shows a buffer the renderer fills in a single frame overflowing, but
not what filled it. If it happens again:

- [ ] Note roughly where you were and what was in view.
- [ ] Reload and walk the same route with `cg_draw2D 0` (hides the HUD). Does it still crash?
- [ ] Then with the HUD back on and `fx_marks 0`.

## 5. Rolling back

Each map's previous builds sit beside it:

- `mp_nuked.ff.bak-20260915-193103` is v27, `-174431` is v26.
- `mp_area51.ff.bak-20260915-193107` is v27, `-174428` is v26.
- `mp_kowloon.ff.bak-20260915-193111` is v2 (the one that crashed).
- `zombie_coast.ff.bak-20260915-193622` is v31, `-185322` is v29.

The v25 builds of nuked and area51, which loaded but were bright and had no footsteps, are in
`Desktop\My Projects\codport-backups\plutonium-before-allmaps-20260915-193613`. Nothing was deleted.
