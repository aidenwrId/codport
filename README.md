# codport: COD Universal Map Porting Tool

**codport ports Call of Duty maps from older Treyarch and Infinity Ward games into Call of Duty: Black Ops II** (PC, played through the [Plutonium](https://plutonium.pw) client).

The main target is Black Ops 1 zombies maps. Its flagship port is **Call of the Dead** (`zombie_coast`), rebuilt to play in Black Ops II as close to 1:1 with the original as the engine allows:
- George A. Romero's AI;
- the water and freezing;
- the lighthouse and ziplines;
- the Easter egg;
- the map's own lighting, sounds and weapons.

It is not a file converter that copies bytes and hopes. Every source asset is parsed into a neutral intermediate representation (CODIR). The tool compares it against what Black Ops II can actually express, converts it, builds the BO2 fastfile and audits the result. **Everything it could not do is reported, not hidden.**

> **No game content is in this repository.** codport works only on game files you already own. It ships no Call of Duty assets, binaries or decompiled game scripts, and downloads none.

---

## Why it exists

Older Call of Duty maps are being lost. Their games' official mod tools are gone, incomplete or were never released, and their file formats are undocumented. Players can no longer run many of these maps on modern community clients. Black Ops II, through Plutonium, has the most active modding scene, but a map built for another engine generation can't simply be loaded into it. The engines differ in:

- shaders and material systems;
- world (BSP) layouts;
- lighting formats;
- sound banks;
- animation systems;
- the scripting API.

codport bridges that gap. It is also a body of reverse-engineering work: undocumented formats decoded, behaviour measured against the real games, and every discovery written down in code comments, tests and docs.

---

## What it does

| Area | How |
|---|---|
| **Detection** | Identifies the source game and map from fastfile signatures read off real retail files. |
| **Extraction** | Reads source fastfiles with [OpenAssetTools](https://github.com/Laupetin/OpenAssetTools) (OAT), including codport's own world dumpers for `GfxWorld`, `clipMap_t`, `ComWorld` and `MapEnts`. |
| **CODIR** | A neutral, engine-independent description of every asset's *meaning* (not its bytes), so N source games need N plugins plus one Black Ops II backend. |
| **Learned BO2 database** | BO2's technique-set names are hashed and undocumented, so codport learns what Black Ops II can express by introspecting ~5,900 stock materials, plus images, effects and script symbols, from *your own* install. Source materials are matched by behaviour, not by name. |
| **World** | Compiles the map's own surfaces, convex brushes, collision, cells, lightmaps, light grid and reflection probes into a native BO2 world, through a patched OAT linker (patches in `tools/oat-world/`). |
| **Shaders** | Ports Black Ops' own SM3 shaders to BO2's D3D11 pipeline, with an in-repo shader emulator/test harness that checks the port against the original pixel for pixel. |
| **Lighting and colour** | Carries the source lightmaps and light grid, and fits the source game's colour grade from captured frames (`tools/gfxcap`, a D3D9/D3D11 frame-capture DLL). |
| **Models, materials, textures** | DDS → IWI, BO1 specular/gloss conversion, LOD and bone limits checked against the engine's real limits. |
| **Sound** | Converts the map's own sound banks and alias tables into BO2 `.sabl/.sabs` banks, keeping BO1's mixing, ducking and falloff. |
| **Scripts (GSC/CSC)** | A real lexer, parser and AST translator from Black Ops / World at War GSC to Black Ops II. It does not do text substitution. Output is regenerated from the tree, compiled with gsc-tool, and checked against BO2's real function tables. An unsupported call is flagged, never replaced with a guess. |
| **Zombies adapter** | Maps the source game's zombies framework onto BO2's (`_zm`): spawners and zones, risers, perks, power-ups, wall buys, the mystery box, last stand, the announcer and footsteps. |
| **Boss AI** | A from-scratch Black Ops II implementation of Call of the Dead's George A. Romero, written against the original BO1 director script: his calm and anger states, lamp states, buffs, slams, water behaviour, leaving and returning, and his voice. |
| **Second arsenal** | Optionally builds Black Ops II's own guns beside the map's, chosen at game start. It handles name clashes (renamed weapons and view animations), wall-buy chalk drawn from the gun's model, Pack-a-Punch camos and balance. |
| **Validation and repair** | 48 post-build audits (techsets, draw ranges, collision, light grid, sound banks, script links, engine limits and more), with bounded, logged, idempotent repair rules. |
| **Reports** | Fidelity and source-vs-port difference reports, plus every finding with its cause and fix. |

### Supported sources

| Game | Engine | Status |
|---|---|---|
| Black Ops | t5 | **Primary target.** Call of the Dead and Der Riese ported. |
| World at War | t4 | Sound, textures, lightmaps, FX, colour grade and weapons convert. Maps are in progress. |
| Modern Warfare 3 | iw5 | Verified (multiplayer maps) |
| Modern Warfare 2 / Call of Duty 4 | iw4 / iw3 | Supported |
| Black Ops II | t6 | Same-engine rebuild (verified) |
| Later games | — | Via extracted asset dumps (Greyhound/Wraith) |

---

## Status: Call of the Dead (`zombie_coast`)

Current build **v192**, after 190+ iterations, each one tested in game. The `docs/devlog/` notes track every build.

**Working in game:**
- George rises, leaves and returns, gets angry and calms down. His lamp follows his damage, and his screams stun players.
- His speed and electric buffs work: super sprinters and electrified zombies.
- Water slows and freezes zombies and players, with the freeze-shatter deaths.
- The ziplines, the flinger, the lighthouse beam that marks the Pack-a-Punch location, and the lifeboats and crane hooks all work.
- BO1 perks, perk lights, door sounds, the announcer, footsteps and the Easter egg steps all work.
- When a player goes down in solo with Quick Revive, the zombies retreat as they do in BO1.
- AI walls around props stop zombies but not players, and a stuck-AI watchdog frees zombies that get trapped.

**Open issues** (tracked in [`docs/devlog/HANDOFF_COTD_2026-11-16.md`](docs/devlog/HANDOFF_COTD_2026-11-16.md)):
- Viewmodel gloss and riser smoke still need side-by-side BO1/BO2 frame captures.
- Wunderwaffe chain-hit timing, the Max Ammo announcer cut-off and wall-chalk alignment need in-game evidence.
- The BO2 Death Machine is not carried yet. The power-up code hardcodes BO1's.

A port is a very large head start, not automatically a finished map. The reports say plainly what still differs.

---

## Requirements

codport drives external tools. You supply them and the games:

| Tool | Used for |
|---|---|
| Python 3.11+ (3.14 tested) | codport itself (`numpy`, `Pillow`, PySide6 for the GUI) |
| [OpenAssetTools](https://github.com/Laupetin/OpenAssetTools), built with the patches in `tools/oat-world/` | Reading source fastfiles, linking the BO2 fastfile |
| [gsc-tool](https://github.com/xensik/gsc-tool) | Compiling and verifying translated scripts |
| Your Black Ops II install, plus the source game | Learning what BO2 expects; the source map |
| [Plutonium](https://plutonium.pw) | Playing the result |
| ffmpeg (optional) | Audio checks |

`codport doctor` reports what it found. It auto-detects OAT, the games under `Program Files (x86)\Activision` and Plutonium's storage folder.

---

## Usage

```bat
:: identify a map without touching it
python -m codport analyze "C:\...\zone\common\zombie_coast.ff"

:: full port into a project workspace (source files are never modified)
python -m codport convert "C:\path\to\coast" --project .\zombie_coast_bo2 --profile zombies

:: afterwards
python -m codport report   .\zombie_coast_bo2     :: fidelity breakdown
python -m codport compare  .\zombie_coast_bo2     :: source vs port, per asset type
python -m codport validate .\zombie_coast_bo2     :: re-run the checks

:: audit the built fastfile (48 checks; must say ok=True before installing)
python tools\diagnostics\audit_build.py .\zombie_coast_bo2

:: script-only fixes, without a full rebuild: hot-swap changed functions into Plutonium
python tools\dev\hotpatch.py .\zombie_coast_bo2
python tools\dev\hotpatch.py .\zombie_coast_bo2 --remove
```

A full Call of the Dead conversion takes about 15 minutes. There is also a GUI: `python -m codport` with no arguments, or the packaged `codport.exe` built by `Build.ps1`.

### Tests

```bat
python -m pytest -q
```

1,377 tests cover the GSC parser and translator, the formats, the world compiler inputs, shader porting, sound, zombies scripts and the map patches. Many tests are pinned to a specific in-game bug report, so the fix for that failure stays fixed.

---

## Repository layout

```
codport/
  plugins/    source-game readers (Treyarch t4/t5/t6, Infinity Ward iw3-iw5, asset dumps)
  codir/      the neutral intermediate representation
  detect/     fastfile and game detection
  formats/    binary formats: DDS, IWI, glTF, world packages, FX packages, sound banks, GSC binaries
  convert/    the conversion pipeline and per-asset converters
  bo2/        the Black Ops II backend: native world, brushes, light grid, techsets, zombies, weapons
  shaders/    SM3 -> D3D11 shader porting, emulator and test harness
  gsc/        GSC lexer, parser, AST, translator, compiler bridge, map patches, George's AI
  validate/   validators, repair rules, the 48-check output audit
  report/     fidelity and differential reports
  gui/        PySide6 front end
  mods/       optional mods (cel shading, mod stacking)
tests/        177 test files
tools/
  oat-world/    patches to OpenAssetTools (world compiler, dumpers, collision, draw ranges)
  gfxcap/       D3D9/D3D11 frame capture for comparing renders between the two games
  dev/          hotpatch: swap changed GSC functions into a running install
  diagnostics/  build audit, grade fitting, shader disassembly, minidump triage
  debug_menu/   an in-game debug menu (freeze AI, trigger George's actions, prop diagnostics)
  ...
docs/
  ARCHITECTURE.md, USAGE.md, LIMITATIONS.md, WORLD_PORTING.md, PC_PORTING_AUDIT.md, ...
  devlog/       per-build handoff notes for the Call of the Dead port
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the design and [`docs/LIMITATIONS.md`](docs/LIMITATIONS.md) for what cannot be done and why.

---

## How the work is done

- **The original is the reference.** Each gameplay fix starts from the BO1 script or data and reproduces its behaviour, written up in the code next to the fix.
- **Fix the failure class, not one instance.** A bug in one asset gets fixed in the converter, with a test, so every map benefits.
- **Never hand-edit outputs.** Every change lives in the tool and is reproducible from the source files.
- **Audit before install.** A build is installed only if its audit passes, with a backup and a hash check.

---

## Third-party code and licences

- `tools/oat-world/*.patch` are changes to **OpenAssetTools** (GPL-3.0, see `tools/oat-world/LICENSE-OpenAssetTools.txt`).
- **gsc-tool** is used as an external program (`tools/gsc-tool/LICENSE-gsc-tool.txt`). Its binary is not included.
- No Activision assets, binaries or decompiled scripts are included.

## Legal

codport operates only on files you supply and already have legitimate access to. It bundles no copyrighted game content, downloads no game data and circumvents no protection. Call of Duty and Black Ops are trademarks of Activision Publishing, Inc. This project is not affiliated with or endorsed by Activision.

## Author

Aiden Hein ([@aidenwrId](https://github.com/aidenwrId)). Independent developer working on game preservation, reverse engineering and modding tools.
