# Using the tool

## 0. First run

```bat
codport.exe doctor
```

Shows every tool it found, every game it found, and what it can therefore do.
Fix anything marked missing before converting. Settings are saved to
`%LOCALAPPDATA%\codport\toolchain.json`.

Required:

- **OpenAssetTools** — `Unlinker.exe`, `Linker.exe`, `ImageConverter.exe`, all
  from the *same* release (mixing versions produces zones the other half cannot
  read). Auto-detected in `Downloads\oat-windows`.
- **A Black Ops II install** — not for its assets, but so the tool can learn
  what BO2's shaders expect. Without it, material matching is badly degraded
  and the tool says so.

Recommended:

- **gsc-tool** (xensik) — compiles translated GSC so syntax errors are caught
  before the map is launched.

---

## 1. Look before you convert

```bat
codport.exe analyze "G:\...\Call of Duty - Black Ops\zone\common\zombie_cod5_factory.ff"
```

Non-destructive. Prints what it identified and why:

```
Detected Game:  Call of Duty: Black Ops
Confidence:     99%
Detected Map:   zombie_cod5_factory
Detected Type:  Zombies
Supported:      yes - fastfiles readable via OpenAssetTools

Evidence:
  - zombie_cod5_factory.ff: magic 'IWffu100' version 473 -> Call of Duty: Black Ops (verified)
  - map name "zombie_cod5_factory" matches the zombies naming convention
```

Add `--detect-only` to stop after identification.

---

## 2. Convert

```bat
codport.exe convert "G:\...\zombie_cod5_factory.ff" ^
    --profile zombies ^
    --project D:\ports\derriese
```

Takes a few minutes. The first run also builds the BO2 compatibility database
(~1–2 minutes, cached afterwards).

| Option | Purpose |
|---|---|
| `--profile` | `full` `visual` `gameplay` `assets` `zombies` `multiplayer` `campaign` `custom` |
| `--no-build` | convert but don't link |
| `--max-iterations N` | repair-loop budget (default 4) |
| `--rebuild-db` | re-learn the BO2 database first |
| `-v` | per-asset progress |

Output:

```
Port Fidelity
==============================================
  Geometry         16%   weak
  Textures         97%   strong
  Materials        93%   strong
  Lighting         80%   good
  Entities         97%   strong
  Scripts          82%   good
  World            35%   weak
----------------------------------------------
  OVERALL          63%   approximate
```

**Read the verdict line and the caveats, not just the number.**

---

## 3. Read the reports

```bat
codport.exe report  D:\ports\derriese     :: fidelity, per dimension
codport.exe compare D:\ports\derriese     :: source vs port, per asset type
```

Raw JSON lives in `<project>\reports\`:

| File | Contents |
|---|---|
| `findings.json` | every problem: cause, fix, whether it auto-repaired |
| `fidelity.json` | dimension scores and the reasoning |
| `diff.json` | source vs port asset counts and coverage |
| `analysis.json` | detection, inventory, full dependency graph |

Every external tool invocation is in `<project>\logs\` verbatim.

---

## 4. Install and test

```powershell
.\Install-ToPlutonium.ps1 -Project D:\ports\derriese -Name derriese_port
```

Deploys everything the map needs, and backs up anything it replaces:

```
mods\derriese_port\mod.ff          the fastfile
mods\derriese_port\images\*.iwi    loose textures  (167 for Der Riese)
mods\derriese_port\scripts\zm\     the translated GSC + adapter stub
mods\derriese_port\mod.json        manifest, carrying the port's fidelity score
```

Loose textures are **not optional**. Working Black Ops II map mods keep image
headers in the fastfile and the pixel data beside it; a fastfile-only install
unlinks with "Could not find data for image". Real map mods ship hundreds of
them — `mp_area51` has 1429.

Batch-install every map you have ported:

```powershell
.\Install-ToPlutonium.ps1 -From D:\ports
```

Then in the Plutonium launcher: **Black Ops II → Zombies**, set the **Mod**
dropdown to your mod, and start a map. The command-line equivalent is
`+set fs_game mods/derriese_port`.

Other flags: `-WhatIf` (show, change nothing), `-List`, `-Uninstall`,
`-NoScripts`, `-GlobalScripts`, `-PlutoniumRoot <path>`.

The installer refuses rather than risking damage: it will not install a
fastfile built under the wrong zone name, and it will not install two projects
that resolve to the same mod folder.

> The zone name must stay `mod`. Plutonium requests the fastfile "mod", a
> fastfile embeds its own zone name, and a mismatch hangs the game on a black
> screen with nothing logged. The tool enforces this and repairs it if changed.

---

## 5. When something is wrong

**Start with the Error Log / `findings.json`.** Every finding carries the
source asset, the likely cause, a suggested fix, whether automatic repair was
possible, and every repair attempt made.

Common cases:

| Finding | Meaning |
|---|---|
| `MAT_POOR_TECHSET_MATCH` | No BO2 shader behaves much like the source's. Override it (below). |
| `MAT_TEXTURE_DROPPED` | A texture wasn't extractable, so the binding was removed to keep the material loadable. |
| `MDL_LOD_PROMOTED` | Model exceeded 65535 verts; a lower LOD was used. Split the mesh to keep full detail. |
| `MDL_MATERIAL_MISSING` | Model dropped because its materials didn't convert. |
| `SCR_UNSUPPORTED_CALL` | A builtin with no BO2 equivalent. Left in place deliberately — rewrite that logic. |
| `SCR_INCLUDE_UNCONFIRMED` | Path not found in the BO2 fastfiles scanned. Often fine; verify it. |
| `DB_DEGRADED` | No BO2 install configured. Material scores are not trustworthy. |

---

## 6. Manual overrides

Edit `<project>\project.json` and re-run `convert` on the same `--project`.
Overrides always beat the converters.

```jsonc
{
  "material_mappings": {
    "mc/berlin_wall_01": "mc_lit_sm_r0c0n0s0_zqq1fze7"
  },
  "script_mappings": {
    "buttonPressed": "attackButtonPressed"
  },
  "asset_replacements": {
    "zombie_factory_bearpile": "prop_box_01"
  },
  "ignored_assets": ["viewmodel_zombie_tesla_up"],
  "overrides": [
    { "kind": "transform", "target": "prop_crate", "action": "set",
      "value": { "scale": [1.0, 1.0, 1.0] }, "note": "why" }
  ],
  "build": { "zone_name": "mod", "max_repair_iterations": 6 }
}
```

---

## 7. Porting from a game with no fastfile reader

Black Ops III and newer have no public fastfile reader. Extract with
**Greyhound** or **Wraith**, then point the tool at the output folder:

```bat
codport.exe convert "D:\wraith\exported_files\black_ops_3" --project D:\ports\bo3map
```

It converts models, materials and textures. It will tell you plainly that an
asset dump contains **no entity list and no gameplay layer** — you place the
geometry and author the gameplay yourself.

---

## Running from source

```bat
python -m pip install PySide6 pillow numpy pytest
python -m codport doctor        :: CLI
python -m codport               :: GUI
python -m pytest tests -q       :: 102 tests
```

Rebuild the exe. `Build.ps1` installs any missing dependencies, runs the tests
first, builds, and smoke-tests the result — it refuses to build if the tests
fail:

```powershell
.\Build.ps1              # test, build, smoke-test
.\Build.ps1 -Clean       # full rebuild from scratch
.\Build.ps1 -TestsOnly   # just the tests
.\Build.ps1 -SkipTests   # build without testing (not recommended)
```
