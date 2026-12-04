# Call of the Dead port: handoff, 2026-11-16

This picks up from `HANDOFF_COTD_2026-10-04.md`. That file's working rules still apply.

## State

- **Installed: v192** (2026-11-16 15:44), sha256 `f2017c6f…a184ff5` (matches the audit). Backup: `zombie_coast.ff.bak-pre-v192-*`. v191 notes below still apply.
- **v191** (2026-11-16 07:04).
  - Audit `ok=True`, 0 blocking.
  - Installed .ff sha256 `4d99bc31…56fd6da` matches the audited file.
  - Backup: `zombie_coast.ff.bak-pre-v191-*`.
  - Sound banks unchanged; the images were synced.
- **Tests:** 1377 passed, 2 skipped.
- **Hotpatch:** removed (to the Recycle Bin). Everything it carried is in v191.
- **Scratch copies:** `.claude_work\` holds decompiled BO2 stock scripts (`t6dec\decompiled	6`), copies of v190's scripts, and build/audit logs. They can go to the Recycle Bin.

## Fixed in the tool (tester list of 2026-11)

| # | Bug | Cause | Fix | Where | Delivered by |
|---|---|---|---|---|---|
| 1 | No screen stun when George is shot | BO1's `scream_a_watcher` and `director_scream_delay` both call `director_blur` (electrocution shell shock, 1.7 s, every player). The port only shook the screen. | `codport_george_blur` runs on the rage's `scream_a` note (or at the rage's end if the note never comes) and in the water scream. | `director.py` | v191 |
| 3 | George attacks the ground with no target | The speed buff played `zm_boss_enrage` with no substate, which picks substate 0, a slam. | It now plays substate 1, the scream, as BO1's `enrage_start_scream` does. | `director.py` | v191 |
| 4 | George walks backward toward players (best guess) | A setpiece cut short by `killanimscript` never reset `orientmode`. | `codport_george_setpiece` always resets to "face default". | `director.py` | v191 |
| 6 | Lamp doesn't change with health | The lamp only changed while he was angry, and every calm reset it to docile. | The lamp follows damage only, as BO1's `director_watch_damage` does: docile, then full, damaged, blinking. | `director.py` | v191 |
| 7 | Permanent run after respawn | The run cycle was set once. Later setters, such as BO2's spawn function with the round speed or the water script, then stuck. | `codport_george_run_keeper` holds walk when calm and sprint when angry, every 0.5 s, like BO1's `director_zombie_choose_run`. | `director.py` | v191 |
| 8, 24 | George and zombies chase a player downed solo | BO2 already has BO1's retreat (`_zm::default_find_exit_point`), but it sends zombies to `level.enemy_dog_locations`. The port carried none, so they stood still, and the stuck watchdog then moved them back toward the downed player. | BO1's `<zone>_spawners_dog` points become the zone's `dog_location`s. The watchdog and George's buffs and slams hold during `wait_and_revive`. (The earlier custom `codport_solo_flee` is removed.) | `zombies_ai.py`, `zombies_adapter.py`, `director.py` | v191 |
| 12 | Super sprinters revert to sprint | The buff never set BO1's `speed_buff` flag, which the water script reads, and BO2's last-zombie speed-up resets anything not exactly "sprint". | `codport_zombie_speed_buff` sets `speed_buff` and keeps "super_sprint" on land. The activation scream also buffs from round 6 (BO1's `director_zombie_sprint_watcher`). | `director.py` | v191 |
| 14 | Zombies freeze at the lighthouse's foot | BO2 actors' taller bounds touched the sea volume from the floor above it. The water triggers are exact source brushes, one each. | Water counts only when a point 12 units above the feet is inside (`codport_touching_water`). | `map_patches.py` | v191 |
| 15 | BO1 Mustang & Sally when downed with the BO2 guns | BO2 gives `level.default_solo_laststandpistol` in solo, and that is BO1's `m1911_upgraded_zm`. | With the BO2 arsenal, it is set to the BO2 M1911's upgrade. | `arsenal_choice.py` | v191 |
| 23 | Semtex unreliable on the egg generators | The proximity was 150 units from the trigger's brush origin. | The proximity is 200 units from the trigger or its power-source struct, where the field burns. | `map_patches.py` | v191 |

**Also fixed:** George's voice lines used `playsound(alias, notify)`. BO2's playsound takes no notify (the audit warned about it), so every line blocked his voice for the full 6-second timeout. It now uses `playsoundwithnotify`.

**New diagnostics in `console_zm.log`:**
- `codport george: swing missed, hit by reach at N units` (bug 2);
- `codport george: slam shocked a player at N units` (bug 5);
- `codport spawn: zombie entered at X outside every opened zone` (bug 9);
- `codport george: speed buff on a zombie at X` (bug 11). Every super sprinter should have one of these lines.

## Left as BO1 behaviour (user agreed)

- **13:** electrified zombies stay electrified until death or the V-R11. BO1's `zombie_set_electric_buff` never clears the charge.
- **2 and 5 match BO1's numbers, unless the logs show otherwise:**
  - calm reach is 96 on the same floor;
  - the slam shocks players within 1024 units, in sight, within 96 units of height, on the ground.

## Still open

- **9 (spawns in unopened areas):** needs the new `codport spawn` lines to name the points.
- **10 (ground smoke on spawns):** riser effects not investigated yet.
- **11 (natural super sprinters):** zombies run on stock zm_nuked's ASD. Some of its `zm_move_sprint` substates look like super sprints. The fix is to find which substates, then restrict natural sprinters to BO1-like ones (`setanimstatefromspeed` hook).
- **16 to 19 and 22 (weapons):**
  - M14 reload;
  - glossy viewmodels;
  - Wunderwaffe chain hits;
  - AK74u damage;
  - TranZit PaP camo on the BO2 guns. `alt_arsenal` copies the donor's camo assets, so their index-39 group needs pointing at BO1's PaP material.
- **20 (Max Ammo line cut off):** the alias row is `streamed`, LimitCount 1, EntityLimitType oldest, PitchMin/Max 199.97 (suspicious). Compare with BO1's row and check for a double play.
- **21 (wall chalk mismatch and offsets):** see `bo2/wall_chalk.py` and `codport_wall_shift`.
- **25 (suggestion):** BO2 Death Machine.
- **George stuck by the generator below PHD:** the v190 watchdog shrinks him. Check the next log.
- **Lighthouse first-floor water/ice clipping:** needs the BO1 vs BO2 capture.
- **Lighthouse light with PaP:** resent since v175. Still reported, so check whether the list predates that.


## v192 (2026-11-16 evening)

- **16, BO2 M14 reload:**
  - **Cause:** a fastfile holds one xanim per name, and the project's copy wins. BO2's `m14_t6_zm` names `viewmodel_m14_reload_empty`, the same name as BO1's empty reload, and BO2 changed that animation. So the BO2 M14 played BO1's empty reload on its own model.
  - **Fix:** `alt_arsenal.write_alt_arsenal` now carries any donor view animation that differs byte for byte from the map's own as `<name>_t6`, renaming it in the cpxa header (`renamed_cpxa`). The weapon file then names that copy. Identical animations stay shared; most are, since BO2's zombies reuse BO1's animations.
  - **Tests:** `tests/test_alt_arsenal_anims.py`.
- **The new diagnostics:** `println` didn't show up in `console_zm.log` (the 07:54 session was menus only, so this is unconfirmed). If none of the `codport ...` lines appear after a real game, they need a dvar-gated `IPrintLn` instead.
- **Not done, and why:**
  - **25 (BO2 Death Machine):** BO2's powerup code hardcodes `minigun_zm` (`_zm_powerups`, about 10 places), and no donor dump carries BO2's minigun. It would need a new donor zone plus replaced powerup functions. It's a suggestion, not a bug.
  - **22 (camo):** BO1 had no Pack-a-Punch camo at all. Both arsenals already share `mc/mtl_weapon_camo_zombies`. Needs the tester to say which look they want.
  - **17 (gloss), 10 (riser smoke), 18 (Wunderwaffe), 20 (Max Ammo), 21 (chalk):** need gfxcap captures, clips or logs from a played game. The code matches BO1 or shows nothing wrong when read.

## Next build

1. Do the asset fixes above.
2. Convert (`python -m codport convert %USERPROFILE%\Desktop\coast --project <proj> --profile zombies`, about 15 minutes).
3. Run `audit_build.py` and require `ok=True`.
4. Close the game.
5. Back up the .ff.
6. Copy the .ff, sync the images and copy any changed banks.
7. Hash-check against the audit.
