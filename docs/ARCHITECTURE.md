# Architecture

## The one idea

```
Game A ─┐
Game B ─┤
Game C ─┼→ CODIR → BO2
Game D ─┤
Game E ─┘
```

Every source game converts **into** a neutral intermediate representation.
Only the Black Ops II backend converts **out** of it. That is N plugins plus
one backend, instead of N×M direct conversion paths — and it is why adding
Ghosts later cannot require touching the BO2 code.

The constraint is enforced socially and structurally: nothing under
`codport/plugins/` imports from `codport/bo2/`.

---

## Pipeline

```
SOURCE GAME
  → detection        fastfile magic + version, directory layout, naming
  → extraction       OpenAssetTools Unlinker; source files never modified
  → harvesting       recover referenced assets from the game's sibling zones
  → normalisation    everything becomes CODIR
  → dependency graph what requires what; closure = what must ship
  → BO2 database     learned by introspecting the user's own BO2 install
  → conversion       images → materials → models → entities → world → fx → scripts
  → zone assembly    the OAT zone project
  → build            OpenAssetTools Linker
  → validate         checks that run after conversion and after each build
  → repair           bounded, logged, idempotent rules
  → reports          fidelity, differential, every finding
```

Conversion order is not arbitrary. Materials need images to exist before they
can decide which bindings are resolvable; models need materials for the same
reason; FX must resolve before scripts so `loadfx` calls can be rewritten.

---

## CODIR

CODIR records **meaning**, not bytes.

Not "this is a T5 material with techset `mc_l_sm_b0c0n0s0`" but "this surface
binds a colour map, a normal map and a specular map, is alpha tested, and is
not two-sided". That description is portable; the techset name is not.

Two rules hold throughout:

1. **Nothing is silently dropped.** Source data with no CODIR field goes into
   `extras` so a converter can still see it and report on it.
2. **Units are normalised on the way in.** CODIR is always in Call of Duty
   inches, Z-up — BO2's convention. Plugins for games that differ convert at
   parse time and record that they did.

Mesh and pixel data stay on disk. CODIR holds descriptions, so a
three-million-triangle map is analysed in seconds.

---

## The BO2 compatibility database

The most important design decision in the project.

T6 technique-set names carry a hashed suffix — `mc_sw4_3d_char_cloth_4z8fq5wu`
— and no published list is complete or verifiable. Hardcoding a mapping table
would be inventing data.

So the database is **learned by introspecting the user's own Black Ops II
installation**. Every stock material is a labelled example pairing a technique
set with the texture semantics, blend mode and surface class it is actually
used with. Around 5,900 of them give a checkable picture of what BO2 can
express, automatically correct for whatever version of the game is installed.

It also learns, from the same source:

| Set | Learned from | Answers |
|---|---|---|
| `techsets` | stock material JSON | what shader suits which behaviour |
| `stock_images` | `--list`, contained only | can BO2 supply this texture |
| `linkable_materials` | material dumps, loadable zones only | can BO2 supply this material |
| `stock_fx` | `--list` | what effects exist to substitute with |
| `script_symbols` | compiled GSC symbol tables | is this name in BO2's vocabulary |
| `entity_classnames` | BO2 map mapents | does BO2 have this entity class |

**Contained vs referenced matters enormously.** Unlinker prints `image, name`
for a contained asset and `image, , name` for a reference. An asset every zone
merely references is contained by none of them, so it cannot be resolved at
link time. Treating the two as the same produces unresolvable references that
fail the build — which is exactly what happened before the distinction was
made.

**Loadable vs merely present matters too.** A texture inside `zm_transit.ff` is
real, but a mod cannot reference it, because the linker only loads the common
zones. Hence `stock_images`/`linkable_materials` are gated on
`Toolchain.LOAD_ZONES` while the wider learning sets are not.

---

## Material matching

```
source material
  → render state read from stateBits (not guessed from the name)
  → behaviour signature: semantics + blend + two-sided + decal + surface class
  → scored against every BO2 technique set the database learned
  → ranked candidates with reasons
  → parameter translation
  → BO2 material JSON
```

Scoring is deliberately asymmetric:

- A BO2 techset that samples a texture the source cannot provide reads
  uninitialised data and renders visibly wrong → heavily penalised.
- A source texture with no slot on the BO2 techset simply is not sampled → mildly
  penalised.

Name affinity exists only as a **tie-breaker**. BO2 techset names keep the
family stem with a hash suffix, so when behaviour scores two candidates equally,
the shared stem is real information — but it never promotes a candidate that
behaviour scored worse.

Nothing may score above 95%: a different engine's shader reproducing the same
intent is at best very close.

---

## GSC translation

```
source → LEXER → PARSER → AST → API ANALYSIS → BO2 MAPPING → CODEGEN → gsc-tool
```

A real parser, not text substitution, because these must be distinguishable:

```gsc
playFx(level._effect["fire"], org);      // a call worth translating
print("call playFx to start the fire");  // a string that must not change
/# playFx(debugFx, org); #/              // developer-only: not retail proof
```

Output is regenerated from the tree, so it is always well-formed rather than
patched text.

**An unsupported call is flagged, never replaced with a guess.** A script that
fails to compile tells you exactly what is wrong. One that compiles and silently
does nothing costs hours.

Verified against all 22 shipped Treyarch scripts in Der Riese: zero unmodelled
constructs, and render → re-parse preserves function and call counts exactly.

---

## Convergence

The linker stops at the **first** bad asset. Discovering problems by rebuilding
therefore costs one full link per broken asset, and a map with fifty of them
would never converge inside any sane iteration budget.

So problems are pre-validated at conversion time instead:

- texture bindings against images that **actually converted**, not those merely
  extracted;
- model materials against materials that **actually converted**.

That change alone took the repair loop from 10+ passes to 2.

---

## Honesty mechanisms

These are load-bearing, not decoration:

- `Finding` carries cause, fix, auto-repairability and full repair history.
- `combine()` caps the overall score at its worst heavily-weighted component,
  so one catastrophic failure cannot be averaged away.
- A dimension nothing exercised is **not applicable**, never 100%.
- Coverage is measured against **what the map needs** (the graph closure), not
  against everything extraction produced.
- A match made without knowing what the source binds is capped below the
  reliability threshold, so a guess can never outrank a reasoned match.
- Fastfile signatures record whether they were **verified against a real retail
  file** or taken from published work, and confidence reflects it.
- If blocking findings remain, the report refuses to call the port complete
  whatever the percentage says.

---

## Extending it

**A new source game:** subclass `OatSourcePlugin` (if OpenAssetTools reads its
fastfiles) or `AssetDumpPlugin` (if not), supply `script_include_map()` and
`entity_classname_map()`, register it in `codport/plugins/__init__.py`. Do not
touch `codport/bo2/`.

**A new asset type:** add a CODIR dataclass, a converter implementing
`IAssetConverter`, and a stage in `Pipeline.convert()`.

**A new repair rule:** implement `IRepairRule`, declare the finding codes it
handles, register it in `codport/validate/repair.py`. Rules must be idempotent
— the loop calls them again next pass.

**A new check:** implement `IValidator` and add it to `VALIDATORS`. Validators
report; they never modify.
