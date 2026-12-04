# What this tool cannot do, and why

> **Historical document. Two of its central claims have since been disproved by
> measurement — read `WORLD_PORTING.md` first.**
>
> 1. *"The source map's world cannot be read."* False since 2026-09-14. Black Ops
>    and Black Ops II both already deserialize `GfxWorld`, `clipMap_t`, `ComWorld`
>    and `MapEnts` inside OpenAssetTools; only a dumper was missing. One is now
>    vendored, and 15 stock maps extract and validate clean — real surfaces,
>    vertex and index buffers, collision brushes and planes, light grids, lightmap
>    images and primary lights.
> 2. *"No public T6 world compiler exists."* Obsolete: an experimental one is
>    bundled, with its limits documented in `tools/oat-world/README.txt`.
>
> What remains true is that **writing** a faithful T6 world is unfinished: the
> bundled compiler emits one cell, no portals, zero lightmap UVs and a synthetic
> light grid that no shipped map resembles. A port still is not a finished map —
> but the reason is now the write side, not the read side. Section 1 below is kept
> for the record and is wrong about reading. Its claims about FX, audio and
> lighting predate the same work and deserve the same suspicion.

Read this before trusting any percentage the tool prints.

The value of a porting tool is destroyed by overstating it. A conversion that
silently produces a map which loads and is subtly wrong costs far more time than
one that refuses and says why. Everything below is a real, structural limit —
not a missing feature.

---

## 1. The world shell cannot be compiled

> Superseded. Reading is solved; writing is partial. Current state:
>
> | Asset | What it is | Read from source? | Written to BO2? |
> |---|---|---|---|
> | `GfxWorld` | what you see | **Yes** | geometry yes, lightmap UVs and visibility no |
> | `clipMap_t` | what you collide with | **Yes** | axis-aligned box brushes only |
> | `ComWorld` | the placed lights | **Yes** | sun only, placed lights not yet |
> | `MapEnts` | what runs | Yes | Yes |
>
> The original text follows.

**This is the big one.**

A compiled Call of Duty map is three linked assets:

| Asset | What it is | Can codport build it? |
|---|---|---|
| `GfxWorld` | what you see | **No** |
| `ClipMap` / `ComWorld` | what you collide with | **No** |
| `MapEnts` | what runs | Yes |

`GfxWorld` and `ClipMap` are **BSP-compiler output**. Black Ops II never
received official mod tools, and no public T6 world compiler exists. Nothing
can author these — not this tool, not OpenAssetTools, not anything else
currently public.

**What happens instead:**

- visible world geometry is re-expressed as **static xmodels**, which the
  linker does build and the engine does load;
- brush volumes are written to a Radiant `.map` you can compile yourself if you
  have a workflow for it;
- lighting and entities port properly (see below).

**Consequence:** a ported map is a very strong starting point — all the props,
textures, materials, lighting, spawns, triggers and scripts — but the world
shell itself has to be rebuilt or replaced by a human. The World dimension in
the fidelity report is capped for exactly this reason, no matter how well
everything else converts.

### Why there is no BSP compiler here

Writing one would need two things, and only the first is a matter of effort:

1. a compiler (geometry → surfaces, portals, PVS, lightmaps), and
2. **a T6 `GfxWorld` binary serializer** — the exact struct layout, pointer
   fixup tables and zone-stream alignment for that asset.

Verified on this machine: OpenAssetTools produces **zero files** for
`gfxworld`, `clipmap` and `comworld` even when dumping a *native Black Ops II
map*. It has neither a reader nor a writer for them, so there is nothing to
learn the layout from and nothing to round-trip against. A serializer written
from guesswork would emit a fastfile that crashes the game — strictly worse
than not having one.

What the tool does instead is solve the problem that actually stops a ported
map being usable: you fall through it. See §2.

---

## 2. Collision is assembled, not compiled

Brush collision cannot be rebuilt (§1). But Black Ops II ships a library of
invisible collision primitives — `collision_clip_*` boxes, walls, ramps,
cylinders and spheres, plus `collision_geo_*` variants that stop bullets too —
and placing those as entities is how BO2 mods make geometry solid without a
compiler. They are stock assets, so they are referenced, never rebuilt.

The tool generates a collision shell from two sources:

- **Props.** Every placed static model has known bounds, read from its mesh
  accessor table at ingestion, so a clip volume is fitted to each at its own
  origin and rotation — centred on the model's *bounds*, not its pivot, since
  pivots usually sit at the base.

- **Floors.** AI path nodes sit on walkable ground by definition. Clustering
  them by height and plating each cluster reconstructs the floor without ever
  decoding the map's geometry. On Der Riese that produced **476 floor plates
  across 11 storeys** plus 122 prop volumes.

This is an approximation and is scored as one (capped at 65%). It has not been
walked through in game — that verification is yours to do.

**Superseded where the source world is decoded (2026-09-15).** When the source
map's own convex brushes are ported (`docs/WORLD_PORTING.md`), floor plates are no
longer added. Measured on mp_area51 against the source's own collision, 1,527 of
1,733 plates had sample points in open air past ledges or over drops: they were
fabricated barriers, not floors. The source's brushes and collision triangles are
emitted instead, and the output audit compares spawns, path-node hulls, short
routes and floor heights with the source clipmap.

A further trap that still applies: **models spawned from script are not solid
to players by default.** Every use of `setContents` in shipped Black Ops II
script turns solidity *off*, so the value that turns it on is unproven.

---

## 3. FX are substituted, not converted

`FxEffectDef` changed shape in every engine generation. Verified directly:
OpenAssetTools dumps **no effect content at all** for Black Ops or Black Ops II,
and nothing public can author one. Converting an effect is impossible.

Substituting one is not, and the tool does. Effect path conventions survived
across generations — `impacts/fx_flesh_hit_splat` exists in both games — so each
source effect is matched against Black Ops II's own catalogue by exact path,
then by leaf name, then by behavioural concept (fire, sparks, blood, dust…), and
the map's `loadfx` calls are rewritten to point at the match. On Der Riese that
resolved 72 of 97 effects, 13 of them exact.

This is a **substitution and is reported as one**, with a confidence per effect.
An effect with no plausible match is left unresolved rather than pointed at
something arbitrary: a wrong effect looks deliberate and is harder to spot than
a missing one.

## 3b. Sound is substituted, and the original audio is gone

An earlier version of this document claimed sound was impossible. That was
wrong, and the correction is worth recording: the conclusion had been drawn
from `common_zm.ff`, whose alias CSV dumps a header and no rows. Black Ops II's
**map** fastfiles dump thousands of real alias rows — `mp_nuketown_2020.ff`
alone yields 2,274 aliases and real `.wav` files.

What is still true:

- **The source audio cannot be recovered.** Black Ops' whole install is
  fastfiles, IWDs and video — no loose audio anywhere — and OpenAssetTools
  extracts zero content from all three T5 sound asset types. There is nothing
  to read.

What now works:

- Scripts trigger audio by **alias**, never by filename (`playSound("zmb_laugh")`).
  So the alias is matched against Black Ops II's own catalogue (~4,500 learned
  from your install) and the call is rewritten. `zmb_laugh` → `zmb_laugh_child`
  at 80%.

The map becomes audible at the right moments, **with Black Ops II's audio, not
the original's**. The Sound score measures how much got substituted, not
faithfulness — that is zero either way.

Aliases are loaded per map, so an alias defined in several banks is likelier to
be resident; the matcher prefers those. Anything below 55% confidence is left
silent on purpose, after real output showed an electrical effect landing on a
menu click.

---

## 4. Animations cannot be written

The T6 XAnim binary layout is not writable by OpenAssetTools. `%anim_name`
references in scripts are detected and reported, but the animations themselves
cannot be built. Substitute stock Black Ops II animations or remove the
animated behaviour.

---

## 5. Technique sets cannot be authored

Black Ops II shaders are compiled bytecode and no T6 shader compiler exists.
Every material must reuse a technique set the game already ships.

This is why material conversion is a **matching** problem rather than a
generation one — and why the tool learns BO2's catalogue from your install
rather than guessing.

**Never embed a technique set the game already has loaded.** A rebuilt copy of
one overrides the game's own globally and black-screens the menu with *nothing in
the log*.

**But a reference only resolves if a zone loaded at runtime contains the set.**
Corrected 2026-09-15 (evidence in `docs/SESSION_2026-09-15_NOTES.md` §1): the old
rule here was "always emit references and link against `common_*.ff`". On
mp_area51, 26 of the 69 referenced technique sets -- all 14 `wpc_*` world sets,
the sky set and several model sets -- exist only inside stock *map* fastfiles,
which are never loaded while a custom map runs. Every one was a dangling
reference, and that is why the world and sky rendered black and some props flat
white. Stock maps embed their own map-local sets, so the tool now does the same:

- a set contained in the multiplayer runtime zone set (`code_pre_gfx_mp`,
  `patch_mp`, `code_post_gfx_mp`, `common_mp`, `common_patch_mp`, `dlc*_load_mp`,
  `plutonium_mp`) is referenced;
- any other is embedded under its original name, copied byte for byte from a
  stock donor zone (`codport/bo2/runtime_zones.py`);
- a set found nowhere is a FATAL finding (`TECHSET_NOT_AVAILABLE_AT_RUNTIME`).

The output audit reopens the built fastfile and confirms that the embedded copies
are identical to their donors and that no reference points outside the runtime
set. Linking against `common_zm` or `code_post_gfx_zm` proves nothing for a
multiplayer map: they are not loaded. The zombies runtime set has not been
verified the same way.

---

## 6. Gameplay scripting diverged at Call of Duty 4

For a Treyarch source (World at War, Black Ops) the script dialect is close and
translation is high quality. For an Infinity Ward source (CoD4, MW2, MW3) the
engine API diverged: structural script usually translates, gameplay logic
usually needs hand work.

Calls with no Black Ops II equivalent are **flagged and left in place**, never
replaced with a guess. A script that fails to compile tells you exactly what is
wrong; one that compiles and silently does nothing costs hours.

A clean `gsc-tool` compile proves **syntax only** — it does not prove a builtin
exists.

---

## 7. Some things are known to fail silently

These cost hours to diagnose from scratch, so the validator treats them as
errors even though the game will not tell you:

| Problem | Symptom |
|---|---|
| Zone built under a name other than `mod` | black screen on load, empty log |
| Embedded shared technique set | menu black-screens, nothing logged |
| Uncompressed DDS fed to ImageConverter | `Unknown IWI format: 0` |
| Stale `mod.ff` next to one being verified | bogus inflate errors |
| `stateBitsEntry` of all zeros | `E_INVALIDARG (0x80070057)` the instant the fastfile loads |
| A `.gsc` listed as `rawfile` instead of `script` | `Unresolved external: "main" ... at line 1` — a missing *file*, not a missing function |
| Compiled script with an empty internal name | `has incorrect internal script name ''`, then an access violation |
| Compiled script over 64 KiB | same — its name cannot be addressed by a 16-bit pointer |
| A call into a script Black Ops II does not load | `Unresolved external`, and the map never starts |
| `#using_animtree` naming a tree the game lacks | `unknown anim tree` |
| `setupMiniMap` naming a material that does not exist | access violation reading `0x00000001` — the engine builds a config string out of the material's name |
| An effect material in the wrong shader family | `Vertex type 17 doesn't have the information used by shader …` — a `COM_ERROR` as the effect is precached, after the map has loaded |
| A `light` entity naming a light definition the game will not load | `MakeMixerLight can only be called on ents that have been turned into lights using the 'makelight' command`, then `0xC0000005` during level init — after the player has joined |

Every one of these links cleanly. The linker has no opinion about any of them,
which is exactly why they are checked before it runs.

The last one is worth spelling out, because the material is not wrong — it is
only wrong *for the geometry pointed at it*. Black Ops II submits a particle
cloud through a different vertex declaration than a sprite and gives the two
their own technique-set families, so a cloud's material must be
`particlecloud_` no matter how well an `effect_` shader matches its behaviour.
It is the same split as `wpc_` for world surfaces against `mc_` for models, and
the linker cannot see it: the material and the effect are separate assets, and
each is individually valid.

Measured across 589 stock Black Ops II effects (3,688 element-to-material
bindings) from `common_mp`, `common_zm`, `mp_nuketown_2020` and `zm_transit`:
every `cloud` element draws with `particlecloud_`, and no other element type
ever does. The technique set is therefore chosen from the family the emitter
requires, and `MAT_WRONG_DRAW_FAMILY` fails the build if one slips through.

So is the light entity, for the same reason: both games spell the class
`light` and both carry `radius`, `_color` and `intensity`, but Black Ops II
builds the light from the `gfxlightdef` its `def` key names — and keeps almost
every one of those **inside an individual map's fastfile**. `white_light` and
`gobo_fluorescent_light` are in `mp_dockside.ff`; the only definition in an
always-loaded zone is `light_dynamic`, in `code_post_gfx_mp`/`_zm`.
OpenAssetTools has zone code for `GfxLightDef` but no T6 loader or dumper, so
one cannot be built into the port either.

A light whose definition will not load is therefore dropped and reported
(`ENT_LIGHT_NO_LIGHTDEF`). What is lost is a script-animated light on a map
whose lighting is baked into its lightmap and light grid anyway — worth
strictly less than the level, which is the alternative.

---

## 7b. Per-map interface assets are not in the map

A map fastfile holds the world. It does **not** hold the pictures the game draws
*about* the map, and neither do the shared fastfiles, because they are per-map:

| Asset | Where it must live | Why |
|---|---|---|
| `compass_map_<map>` | the map's own fastfile | nothing looks at it until the map script runs |
| `loadscreen_<map>` | a mod loaded at **startup** | the engine asks for it ~70 log lines *before* it opens the map's fastfile, which is why Black Ops II keeps its own in `dlc0_load_mp.ff` |

The tool recovers both from the source game's `main/*.iwd` archives — ordinary
zip files on the user's own disk — and `codport registry` builds the shared
`mods/codport_maps/mod.ff` carrying every ported map's loading screen at once.

A fastfile stores image *headers*; the pixel data must sit in a loose `images/`
folder beside it. Installing from any directory other than the one the fastfile
was linked against leaves headers with no pixels and reports nothing.

---

## 7c. Parts of a stock map that cannot be reproduced

| Missing | Why |
|---|---|
| `keyvaluepairs, <map>` | OpenAssetTools has no source loader for the type, so it cannot be built at all |
| `configStrings_<map>.csv` | Generated from the map's own content. Only 1584 of `mp_hijacked`'s 9182 lines are shared with `mp_nuketown_2020`, so there is nothing honest to copy. Absence is logged by the game and the strings register dynamically |
| `vision/<map>.vision` | Black Ops uses `r_film*`/`r_bloom*`; Black Ops II uses `vc_*`. **Zero keys overlap.** The colour grading cannot be ported, only re-authored |

---

## 8. Limits that bind in practice

| Limit | Value | Note |
|---|---|---|
| Vertices per LOD | 65535 | Binds first. UV seams and split normals duplicate vertices, so ~55k triangles is the real ceiling per model |
| Faces per surface | 65535 | |
| LODs per model | 4 | |

Both are **per model**, so splitting a mesh into several xmodels spawned at a
shared origin multiplies the budget. The tool's automatic repair is to promote
a lower LOD that fits, and it reports the detail lost. Splitting preserves full
detail but needs mesh surgery, so it is described rather than done silently.

---

## 9. Scores measure what was verified

The fidelity report scores only what the pipeline could actually check.

- A dimension nothing exercised is **"not applicable"**, not 100%.
- The overall score is capped by its worst heavily-weighted component, so one
  catastrophic failure cannot be averaged away by trivial successes.
- No material match is allowed to claim above 95% — a different engine's shader
  reproducing the same intent is at best very close.
- If blocking findings remain, the report refuses to call the port complete
  whatever the percentage says.

**None of it substitutes for loading the map and looking at it.**
