# T6 world compilation: where the fidelity actually goes

Written before implementing the requested `t6bsp` compiler, because the
investigation changed what the right thing to build is.

Every claim below is backed by a file, a line, or a command that was run on
this machine. Nothing here is inferred from documentation.

---

## Summary

**The T6 BSP compilation stage already exists, is integrated, and works.** It is
not the missing piece.

A ported map comes out looking wrong because the *input handed to* the compiler
is 8,368 triangles carrying **one material**, reconstructed from AI path nodes.
The compiler renders that faithfully. Rewriting the compiler would produce the
same floor plates from the same input.

The real gap is one stage earlier, and it is narrow and well-defined:
**OpenAssetTools can already read Black Ops' compiled world into memory but has
no writer to get it back out.**

---

## 1. What already exists

`tools/oat-world/Linker.exe`, built from PR #539
(`LJW-Dev/OpenAssetTools`, branch `bsp-compilation`, commit `e4fb8b47`),
compiles a glTF world into real T6 assets. Source, freshly cloned and counted:

| File | Lines |
|---|---:|
| `ObjLoading/Game/T6/BSP/BSPCreator.cpp` | 1,447 |
| `ObjLoading/Game/T6/BSP/Linker/ClipMapLinker.cpp` | 923 |
| `ObjLoading/Game/T6/BSP/Linker/GfxWorldLinker.cpp` | 884 |
| `ObjLoading/Game/T6/BSP/Linker/MapEntsLinker.cpp` | 174 |
| `ObjLoading/Game/T6/BSP/BSPCalculation.cpp` | 160 |
| `ObjLoading/Game/T6/BSP/Linker/ComWorldLinker.cpp` | 120 |
| `ObjLoading/Game/T6/BSP/Linker/BSPLinker.cpp` | 111 |
| `ObjLoading/Game/T6/BSP/Linker/GameWorldMpLinker.cpp` | 34 |
| `ObjLoading/Game/T6/BSP/Linker/SkinnedVertsLinker.cpp` | 22 |
| **Total** | **3,875** |

It populates the structures the request lists as goals — `GfxWorld` (including
the full `dpvs` static-surface set, sorted surface indices, surface materials,
vis data, shadow flags, static model instances), `clipMap_t`, `ComWorld`,
`MapEnts`, `GameWorldMp`, `SkinnedVertsDef`.

Verified end to end today, not assumed:

```
$ Unlinker --list zombie_coast.ff
comworld,     maps/mp/zombie_coast.d3dbsp
mapents,      maps/mp/zombie_coast.d3dbsp
gameworldmp,  maps/mp/zombie_coast.d3dbsp
gfxworld,     maps/mp/zombie_coast.d3dbsp
clipmap,      maps/mp/zombie_coast.d3dbsp
skinnedverts, skinnedverts
```

and `mp_area51` loads, renders and plays in Plutonium with sun shadows, solid
floors and textured props.

### Its real limits, from its own source

Documented by the author in `GfxWorldLinker.cpp`: **one cell, no portals, one
AABB node** — so there is no PVS and everything draws every frame. Lightmaps
and the light grid are placeholders rather than a bake. These are genuine
limits and worth fixing, but they cost *performance and lighting quality*, not
the map's shape.

---

## 2. Where the fidelity actually goes

The glTF currently handed to that compiler, for Coast:

```
mesh world          1 primitive,   8,368 triangles
mesh xmodel_marker  1 primitive,       2 triangles
mesh sky            1 primitive,      12 triangles

materials: ['mc/lambert1', 'mc/mtl_skybox_zombie_coast']
nodes:     1,236   (95 xmodel placements + entities + 2 world nodes)
```

**Two materials. 8,368 triangles for an entire Call of the Dead.** The `world`
mesh is floor plates derived from the AI path-node cloud; the walls, ceilings,
terrain and every piece of original architecture are simply not in it.

That is not a compiler defect. The compiler was handed a floor and drew a floor.

---

## 3. The actual missing stage

The source fastfile still contains the real world. From codport's own
findings on the Coast port:

```
ASSET_TYPE_UNCONVERTED: gfxworld:    1 asset present in the source zone
ASSET_TYPE_UNCONVERTED: clipmap:     1 asset present in the source zone
ASSET_TYPE_UNCONVERTED: comworld:    1 asset present in the source zone
ASSET_TYPE_UNCONVERTED: gameworldsp: 1 asset present in the source zone
ASSET_TYPE_UNCONVERTED: lightdef:    7 assets present in the source zone
```

And OpenAssetTools can already **read** them:

- `src/Common/Game/T5/T5_Assets.h` defines `GfxWorld` in full — `GfxWorldDraw
  draw` (vertices and indices), `GfxSurface`, `GfxWorldVertex`,
  `srfTriangles_t`, `GfxBrushModel`, `GfxLightGrid`, `GfxCell`,
  `GfxWorldDpvsStatic`. `ASSET_TYPE_GFXWORLD = 0x11`.
- `src/ZoneLoading/Game/T5/` is complete — `ContentLoaderT5`, `XAssets`, and
  generated marshalling under `src/ZoneCode/Game/T5/`.
- Confirmed empirically: `Unlinker --list "New folder (4)/zombie_coast.ff"`
  reads **3,507 assets** including all four world assets, exit code 0.

What is missing is one thing:

- `src/ObjWriting/Game/T5/` contains dumpers for **Image, InfoString, Localize,
  Material, RawFile, StringTable** — and nothing else. There is no GfxWorld
  writer.

So the geometry is parsed into memory correctly today and then discarded
because nothing can serialise it out.

**This is the gap.** Closing it means writing a T5 `GfxWorld` → glTF dumper
against a struct definition that already exists and a loader that already
works — then feeding that into the T6 compiler that already works.

---

## 4. What that changes about the plan

Re-reading the 50-point brief against the above:

| Requested | Status |
|---|---|
| BSP tree generation, GfxWorld, clipMap, ComWorld, MapEnts, GameWorld | **already implemented** (PR #539, 3,875 lines, verified in-game) |
| glTF world input, scene importer, transforms | already implemented |
| T6 struct layouts | already defined in OAT for both T5 and T6 |
| Collision, brushmodels, triggers | implemented in `ClipMapLinker.cpp` (923 lines) |
| Lightgrid | placeholder in PR #539 — **genuine gap** |
| PVS / cells / portals | one cell, all-visible — **genuine gap**, and the brief explicitly allows this as a compatibility mode |
| **Source world extraction (T5 GfxWorld → geometry)** | **not implemented anywhere — the gap that costs the map its walls** |
| Normalized intermediate format, adapters per source game | partially exists as CODIR; worth formalising |
| Validator, install, clean, inspect, CLI | codport has these; `t6bsp`-style CLI would duplicate them |

Building `t6bsp` from scratch in C++ would re-implement the 3,875 lines that
already work, under GPL-3 constraints, and would still render floor plates —
because it would be handed the same 8,368-triangle input.

---

## 5. Recommendation

Attack the gap, not the part that works:

1. **T5 `GfxWorld` dumper** in OpenAssetTools (`ObjWriting/Game/T5/GfxWorld/`),
   emitting glTF in the exact shape `BSPCreator` already consumes. This is the
   whole ballgame: it turns 8,368 triangles of floor into the real map.
2. Same for `clipMap_t` → real brush collision, replacing the generated shell.
3. Then the two acknowledged PR #539 gaps, in order of payoff: **lightgrid**,
   then **cells/portals/PVS**.
4. Keep codport as the driver. Keep PR #539's linker as the backend, patched as
   already done.

Licensing note, since it governs step 1: OpenAssetTools is **GPL-3.0**. codport
currently invokes it as a separate executable and links none of its code, which
keeps codport out of the GPL's reach. A T5 GfxWorld dumper is a *modification of
OpenAssetTools* and must be GPL-3.0, shipped as a patch against the upstream
commit exactly like `codport-intermission-fix.patch` already is. It must not be
absorbed into codport's own source.

---

## 6. Status vocabulary used from here on

Per the brief's rule 39, these are not interchangeable:

`implemented` · `unit tested` · `structurally validated` · `linked` ·
`loads in Plutonium` · `playable` · `fully verified`

Current honest state of the existing pipeline for `mp_area51`: **playable**.
For `zombie_coast`: **linked**, with world assets structurally validated;
not yet confirmed past the loading screen since the world-linker fix.
