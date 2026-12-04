# Call of the Dead (zombie_coast) BO1 → BO2 port: handoff, 2026-10-04

The next session (another account) starts from this file. It covers what is fixed, what is open, how to work, and where everything lives.

## 1. Where things are

| What | Path |
|---|---|
| Tool (codport) | `%USERPROFILE%\Desktop\My Projects\COD Universal Map Porting Tool` |
| Coast builds | `%USERPROFILE%\Documents\codport\zombie_coast_bo2_vNN` |
| Installed map | `%LOCALAPPDATA%\Plutonium\storage\t6\usermaps\zombie_coast` (`zombie_coast.ff` + `images\*.iwi` + `*.sabl/*.sabs` next to the .ff, **not** in `sound\`) |
| Current install | **v171** (2026-10-05, .ff sha `b0502d36…`, audit ok). v170 backup: `zombie_coast.ff.bak-pre-v171-20261005-024824` |
| v170 test list | `V170_MORNING.md` (project root) |
| Older test notes | `COAST_MORNING_TESTS.md` |
| George code + issue list | `George_code\` (`GEORGE_ISSUES.md`, BO1 originals, BO2 port, `bo2_v170\`, `crash_test\`) |
| George code in the tool | `codport/gsc/director.py` |
| Debug menu | `tools/debug_menu/codport_debug.gsc` (installed copy in Plutonium `scripts/zm`), 5 pages |
| Hotpatch generator | `tools/dev/hotpatch.py <project>`, then `python C:/cp_g/merge_props.py` (flare props) |
| Build audit | `python tools/diagnostics/audit_build.py <project>` (must say `ok=True` before installing) |
| Friend test packages | `G:\codport_share\ZombieCoast_BO2_Port_v<N>_Test.zip` |
| Lobby mod | `mods\codport_maps`: **the user maintains it by hand. Never run the registry into it.** |
| BO2 mod tools / Ghidra decomp | `Downloads\v1.0.0` / `Downloads\BlackOps2` |

## 2. Working rules (the user's, non-negotiable)

1. **Fix the whole failure class, not one instance.** Reproduce the engine rule offline, fix every hit, add a test, and add an audit gate.
2. **Never hand-edit outputs.** Fix the tool, then rebuild.
3. **Script fixes go out as hotpatches first** so they can be tested on a map restart. Assets, CSC, materials, FX, sounds and models need a full build (about 50 minutes), so batch them.
4. **Never launch the game.** The user does all in-game testing.
5. **Installing:**
   - install only builds whose audit passes, and only with the game closed;
   - back up the old .ff as `zombie_coast.ff.bak-pre-vNN-<stamp>`;
   - check the installed hash against the audit.
6. **Never hard-delete.** Use the Recycle Bin. Keep only the **5 newest** old versions (backups, build folders, `G:\codport_archive`).
7. **Disk space:** C: is nearly full (about 4 GB). Check free space before converting. The D: root isn't writable; use a subfolder.
8. **Heredocs eat backslashes.** Write anything containing `\` (GSC paths, regexes, C++) with Write/Edit, then grep for mangled text. This bit three times today.
9. **Scope:** zombie_coast zm only. BO2 zm scripts still live under `maps/mp`.
10. **Confirm ambiguous bug reports before investigating.** For example, "friends don't show up" did not mean invisible players.
11. **Downloads need explicit permission.**
12. **Incremental builds are opt-in only**, and off by default.

## 3. Fixed and confirmed in game

**George**
- Loads and rises.
- Return works (+180 yaw fix).
- Leaves when the player is far away.
- All actions play.
- Paged debug menu works.

**Batches A/B/C** (user confirmed "all of that still works and is good")
- Action lock.
- Calm state lasts; shared slam cooldown.
- Slam marker; anger from hitting the player; V-R11 reactivate.
- Forced water exit.
- Zombified body swap with transitions.

**George collision**
- Physics-driven setpieces (`animcustom` + `setanimstatefromasd` + `animmode("normal")`) stopped him passing through rocks. User: "he isn't going thru anything".
- Head hitbox fixed (`setphysparams(15,0,96)`, tall box).

**Freeze and debug menu**
- Freeze fully freezes him (no moving, no hitting).
- Giving weapons from the menu no longer triggers the anti-cheat (`make_room`).

**From v162–v163**
- Door sounds.
- Mule Kick buyable.
- Death Machine and power-up icons (mostly).
- Zipline FOV.
- BO1 perk lights.

## 4. Built into v170, not yet confirmed in game

Test steps are in `V170_MORNING.md`.

- **AI-only prop walls.** Brushes `0x8020000` around each prop collision surface, skipping any that cross route links (`codport/convert/prop_ai_clip.py`, audit gate). George and zombies should stop at rocks, railings and banisters, while players are not blocked.
- **George's eyes.** Glow is re-applied after the rise and after each model swap.
- **George's defeat effects.** Lightning on the neck and spine, and the lamp switches to its defeat glow.
- **Prop diagnostic.** `set codport_debug_props 1` prints each lifeboat and crane hook with its animation length.
- **Head-hit printer.** Prints when "messages + log" is on.

## 5. Open bugs and what each needs

| Bug | Status / finding | Next step |
|---|---|---|
| **Footsteps silent while walking** | The alias plays when triggered by hand and the tables link (audit gate). Walking steps are still silent. Cause unknown. | Use "Surface under me" on the debug menu. Compare the surface type with the footstep table rows. Suspect surface flags on the world brushes. |
| **Lifeboat / small boat by the power ship doesn't animate** | Props are found; animation length 4.3. | v170's `codport_debug_props` output from the user. |
| **Destroyable boxes on the boat are unbreakable** | v164 made 14 BO1 dynEnts into breakable script models. | Confirm in game. |
| **Lighthouse beam, box sky beam, George's water burst all faint; V-R11 is blue; PaP electric looks off** | Shader math matches BO1. BO1's bloom (64x in its final curve) isn't carried, and BO2 vision files have no bloom settings. | gfxcap frame captures, BO1 vs BO2, same spot. Use `lan_capture.py` only, LAN only, never left installed. Then tune a compensation. |
| **Perk lighting too bright** | Light data is byte-identical to BO2's; only Quick Revive differs (BO2 dims it to 64%). | BO1 vs port screenshot of one machine with power on. |
| **Deadshot has no yellow light** | Uses the Double Tap light FX, as in BO1. | Powered-on screenshot, BO1 vs port. |
| **Mystery box has no glow** | — | Same capture pass as the beams. |
| **Flare not on fire** | Props merge step exists (`merge_props.py`). | Recheck in game. |
| **Zombies don't always lose their heads** | v164 carried source hit boxes. | Confirm. |
| **Announcer was still Richtofen (v163)** | v164 removed the guard (`soundexists` is false for streamed aliases). | Confirm. |
| **Revive symbol / QR lights in co-op** | Can't reproduce solo. | A co-op session, or the test player. |
| **Spectator crash** | Reproduces solo: debug "Test player: add", then "End round" hangs (Connection Interrupted). | Log with `set developer_script 1`, `set scr_kill_infinite_loops 1`, `set logfile 2`. |
| **George walks through or on top of zombies** | BO1 never sets push or block settings for him. | Ask whether it happened before v168. |
| **One crash when typing "done", once during load** | Crash address outside any loaded module. | Reproduce. |
| **Random crash 23:02** | Last script error was in the stock health-regen script. | Note it if it happens again. |
| **George textures / HD toggle** | HD `_hd` images remain in `usermaps/images` (harmless). | Clean up only if the user asks. |
| **Xbox 360 MotD pre-alpha** | Paused by the user. T6 v146 big-endian; OAT has the Xenon key but accepts only v147. | — |

## 6. Next build (v171) plan

**Contents:** the physics setpieces, tall hitbox, review fixes and teleport counters, once more crash-free play confirms them. Batch in any asset fixes from section 5.

**Routine:**
1. Convert.
2. Run `audit_build.py` and require `ok=True`.
3. Close the game.
4. Back up the .ff.
5. Install the .ff, images and banks.
6. Hash-check against the audit.
7. Refresh the friend zip (`tar.exe -a` from System32; Git Bash's `tar` writes a plain tar).
8. Check that the README and BUG template are inside the zip.

## 7. Tool changes that also touch Coast (tests pass: 1297)

These were made for World at War support and written so BO1 output is unchanged. **Before shipping v171, convert Coast and diff its `scripts_src` against v170's.** The only expected difference comes from the sibling-function fix below.

**Shared changes**
- **Missing-model precache repair** (`codport/validate/repair.py`):
  - now edits the `scripts_src` copy and recompiles it;
  - before, it silently edited bytecode and did nothing.
- **`.str` writer** (`codport/convert/strings.py`) quotes any bare value. One bare value used to fail the whole localize file.
- **Model-material techset override** (`codport/convert/materials.py`) now respects `behaviour_compatible`. Coast already passed that gate.
- **Translator** (`codport/gsc/translator.py`): unqualified calls into the port's own sibling scripts are kept. Before, they could be deleted as "doesn't exist".
- **Client adapter** (`codport/gsc/zombies_adapter.py`):
  - adds `#include clientscripts\mp\zombies\_zm_weapons` when it's missing (Coast already has it);
  - calls `include_weapons()` before `_zm::init()` when the client has none.
- **World zones** (`codport/bo2/native_world.py`):
  - also accepts unmarked volumes that target spawners (all of Coast's are marked);
  - **`WORLD_ZM_NO_SPAWNING` with 0 zones is now an ERROR**: BO2 kills a player standing in no zone the moment they spawn.
- **Shader port constants** (`codport/shaders/lit.py`): `destructibleParms` defaults to 0. BO1 shaders never use it.
- **New audit gate** `check_client_zombies_loader`: if the server calls `_zm::init`, the client must too. Coast passes.

**WaW-only changes** (gated on `t4`, so they don't touch BO1)
- **`black_ops_lineage()`** (t4 + t5) gates these steps, all unchanged for t5:
  - zombies entities and spawns;
  - image and FX-material separation;
  - dynEnts;
  - the **BO1 shader port**.
- Zombies adapter (weapon table, perks, box, character) runs for t4.
- **Spawners:** `zone_groups` accepts unmarked `info_volume`s targeting actor spawners.
- **Zombie types:** WaW `type "human"` zombie aitypes are recognised, with gibs read from the server character script.
- **Traversals:** `<name>.gsc` falls back to `<name>_zombie.gsc`.
- **Flags:** `flag_init` is added for flags only WaW's framework creates.
- **Client bootstrap:** `clientscripts\_load::main` maps to `_zm::init`.
- **Powerups:** those included from other server scripts are mirrored on the client.
- **Light grid:** WaW grid colours are plain RGB at 2 × byte / 255 (`decode_t4_colors`). Reading them as BO1's packed format turned the view model magenta.
- **Vertex colours:** read as BGRA for t4 too (same `GfxWorldVertex` struct).
- **Technique sets:** WaW sets are renumbered into BO1's 130 slots by name at extraction (`codport/shaders/t4_techsets.py`), so the BO1 shader port reads them unchanged.

## 8. World at War custom maps (Five Nights)

**Setup**
- **Memory note:** `waw-maps-unsupported.md`.
- **OAT T4 build:** `D:\codport_projects\oat-t4` (upstream OAT + B2W patch + codport dumpers).
  - codport dumpers: worldpkg, `.cpxa` xanims (`Game/T4/XAnim/CodportXAnimDumperT4`), technique sets + shader binaries (`Game/T4/Techset/CodportTechsetDumperT4`).
  - **After adding files, run `build\premake5.exe vs2022`**, then MSBuild 2022 (Release, Win32, whole solution).
  - Copy `Unlinker.exe` to `tools/oat-t4` (the exe build bundles `tools/`).
- **Installs:** WaW at `G:\Program Files (x86)\Activision\Call of Duty World At War`; mod tools at `Downloads\New folder (10)`.
- **Test map:** `%LOCALAPPDATA%\Activision\CoDWaW\mods\nazi_zombie_fivenights`.
  - Project: `D:/codport_projects/waw_fivenights_bo2`.
  - Installed in `usermaps\nazi_zombie_fivenights`.
- **Convert another WaW map:** `python -m codport convert "<WaW mod folder>" --project "D:/codport_projects/<name>" --profile zombies`, or use the rebuilt `dist\codport\codport.exe`.

**Launch:** load the codport_maps mod, then in the console run `g_gametype zclassic` and `map nazi_zombie_fivenights`.

**Status (2026-10-05)**
- **Plays in game.** User-confirmed:
  - no death on spawn;
  - zombies spawn;
  - power, perks and the box work.
- **Latest install:** the lighting build, .ff sha `c258120a…`. **Not yet checked in game.**
  - fixes the light grid (the purple arms and gun);
  - fixes vertex colour order;
  - **101 materials** now use WaW's own shaders (was 7).
- **Earlier fixes:**
  - EXE_CLIENT_FIELD_MISMATCH: client bootstrap and powerups;
  - instant death: no zones.

**Next for WaW**
1. **User test:** check the lighting build (purple tint gone? anything darker or brighter?).
2. **Shader port gaps** (the material keeps its BO2 stand-in until fixed):
   - `clothcharrColorMap` sampler: 67 zombie-body materials. A WaW charred-cloth texture needs mapping to an engine or material texture.
   - `lightFalloffPlacement`: 35 omni passes. WaW reads its omni falloff from a curve in the secondary lightmap, and BO2 has no equivalent. Only fixable by building that curve or an analytic falloff.
   - `eyeballSphereMap`: 10 materials.
   - vertex-colour shaders: 11.
3. **Still t5-only, to port for WaW:**
   - BO1 colour grade / vision LUT (`_build_bo1_grade`);
   - layered world materials (`oat.py` `_synthesize_layer_materials`);
   - impact marks.
4. **WaW shared library:** a `source_shared/t4` dump of WaW's `common.ff` / `nazi_zombie_*.ff`, so stock technique sets and assets resolve as BO1's do.
5. **Sun:** the T4 sunParse format (`"format": "t4"`) and single-colour primary lights still go through the BO1 path. Check the sun direction and colour on Five Nights.
6. **Missing models:** 10 Der Riese models exist only as mod-tools raw xmodel v25. No reader yet; Five Nights doesn't place them.
7. **Other gaps:**
   - FX at 46%, sound at 34% (BO2 stand-ins);
   - the map script gives player 1 ten million points (the mod's own code).

**Nuketown (WaW) round, 2026-10-05.** Project `Documents\codport\nuketown_bo2`, source `Downloads\New folder (8)\Nuketown Remastered 1.2`. The user rebuilds the map themselves with the new exe.

Fixed in the tool, not yet tested in game:
- **Blended world materials.** `*15_17`-style names are now recognised (`world_layers.layered_parts`). Their layers are synthesized from `materials/generated/_15_17.json` as `wc/codport_layer_<key>_<k>`. Layer synthesis, layer resolution and vertex layer UVs now run for t4. Before this, 503 of 669 world materials and 1,961 surfaces were dropped.
- **"Caulk Shadow" surfaces.** WaW `wc_tools` surfaces now get BO2's no-draw flag and keep casting shadows (`world_geometry.py`).
- **Blown-out white world.** WaW world (`wc/`) materials keep BO2's world shaders. WaW world shaders read WaW's own two-lightmap layout (the secondary split in halves).

Still open from Nuketown:
1. **Sound.** 683 WaW sound files failed the WAV check (`SND_INVALID_WAVE`) and 0 aliases were named. Find WaW's loadedsound format; B2W handles xWMA/ADPCM.
2. **WaW weapons** (261) and **FX** (595) are not converted. BO2 stand-ins are used.
3. **Lighting.** Decode WaW's lightmap layout so world shaders can be ported 1:1.
4. **Omni lights.** `lightFalloffPlacement` is still unported, now 145 materials on Nuketown.
5. **Unresolved script calls.** 213 `SCR_UNRESOLVED_EXTERNAL` warnings.
6. **Coast check.** A Coast conversion was run into `zombie_coast_bo2_v66` to compare against v170. Its v170 snapshot is in `Documents\codport\coast_v170_snapshot` (its .ff hash matches the installed v170). **The project now holds the new output; the installed v170 is untouched.** Diff `scripts_src` and `zone_source` against the snapshot.

**v171 installed, 2026-10-05.**
- **Build:** the current tool's Coast conversion. Audit `ok=True`, .ff sha `b0502d36…`. 5 .ff backups kept.
- **User report:** "everything looks fine and there is like no difference".
- **What differs from v170** (diffed against `Documents\codport\coast_v170_snapshot`):
  - about 313 effect, HUD and weapon materials now use renamed `_bo1` copies of their images, so they no longer overwrite BO2's;
  - monkey and M14 specular maps use the metal-pack bake;
  - `codport_arsenal_setup()` moved into the main script. It's the in-game start-of-match weapons / Double Tap choice, **not** a lobby option.
  - Everything else is byte-identical.
- **Matryoshka Dolls:** a console `give zombie_nesting_dolls` shows a monkey bomb when thrown. The console skips `coast_offhand_weapon_give_override`, so `player_give_nesting_dolls()` never starts the doll watcher. **Not a bug:** dolls from the box work. Optional: add a debug-menu row that calls `player_give_nesting_dolls()`. CotD has no Cymbal Monkey (`cymbal_monkey_zm` doesn't exist in the port).

**Exe:** `dist\codport\codport.exe` was rebuilt 2026-10-05 with all the WaW and Nuketown fixes (smoke test and doctor OK). The 5 newest `dist\codport.bak-*` folders are kept. A build fails with "Access is denied" if a conversion is using `dist` tools at the same time.

**Concurrent edits:** tool files changed on disk during this session from outside it (another session or Codex). There is no git, so diff carefully before trusting attributions.
