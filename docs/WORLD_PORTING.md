# Porting a map's world: what is known, measured, and still missing

Written 2026-09-14. Everything in this document was measured against real files —
15 stock maps across Black Ops (T5) and Black Ops II (T6). Where a number appears,
it came out of a dump; where something is unknown, it says so.

## The thing that changed

A compiled COD map is four assets that only mean anything together: `GfxWorld`
(what you see), `clipMap_t` (what you collide with), `ComWorld` (the lights) and
`MapEnts` (what runs). Every previous version of this document said the first two
could not be read, so a port had to *infer* a world — floors clustered out of AI
path-node heights, collision fitted to prop bounds, lighting reduced to worldspawn
keys.

That was wrong, and in a way worth recording because it cost the project a lot of
effort: **OpenAssetTools already deserializes all four assets for both games.**
`src/ZoneCode/Game/T5/T5_Commands.txt` declares `GfxWorld`, `clipMap_t`,
`ComWorld` and `MapEnts` as assets, so generated zone code parses every field of
them into memory. Nobody had written a *dumper*. Nothing needed reverse
engineering; ~1,200 lines of C++ turned an impossibility into a solved problem.

The dumpers live in the vendored fork (`vendor/oat-src`, patches in
`tools/oat-world/`) and write a **world package**: one directory per map, JSON
manifests plus fixed-layout binary side-cars. `codport/formats/worldpkg.py` reads
and validates it; `codport/codir/world.py::SourceWorld` carries the summary.

## What comes out

Two representative maps, both validating structurally clean:

| | BO1 `mp_area51` | BO1 `zombie_cod5_factory` |
|---|---|---|
| world vertices | 234,312 | 479,818 |
| world triangles | 154,609 | 337,703 |
| surfaces (all lightmapped) | 6,217 | 11,826 |
| cells / portals | 33 / 234 | 33 / 150 |
| static model placements | 6,964 | — |
| collision brushes / sides / planes | 11,819 / 12,491 / 8,586 | 12,288 / — / — |
| collision triangles | 22,052 | 61,090 |
| primary lights | 27 | 81 |
| light grid entries / colour sets | 49,036 / 32,001 | 21,146 / 19,876 |

Compare that with what the path-node reconstruction produced for Der Riese: 598
volumes and 476 floor plates. The difference is not a tuning improvement.

## How the extraction is known to be correct

Structural validation (`WorldPackage.validate()`) checks that every blob's size
equals its declared `count × stride`, that every surface's vertex and index ranges
lie inside the buffers, that every brush's side range lies inside the side array,
that every brush side's plane index resolves, and that the triangle total matches.
All 15 maps pass with zero problems.

Structural checks only prove self-consistency, so two semantic checks prove the
*decoding*:

1. **Decoded vertex positions reproduce the `GfxWorld` header bounds exactly.**
   Not approximately — the min and max of 234,312 decoded positions equal the
   stored bounds to the last digit. A wrong stride or field order cannot do that.
2. **Zero of 714,130 decoded normals are non-unit**, over two maps.

Keep both as the regression test. They are cheap and they catch the class of bug
that otherwise ships silently.

That second check also settled a real question. OpenAssetTools has *two* packed
unit-vector encodings, and T5 uses the four-byte "scale based" one while T6 uses
the 10-bit "third based" one. A hand-rolled `byte / 127.5 - 1` approximation
produced normal lengths spanning 0.9836–1.0081; the engine's own decoder produces
0.9938–1.0057. The approximation agrees only while the scale byte happens to be
constant, so the engine's decoder is what the dumper calls.

## A bug this found

`BSPLinker.cpp` registered the compiled clipmap as `ASSET_TYPE_CLIPMAP` (0xB).
Stock Black Ops II ships it as **`ASSET_TYPE_CLIPMAP_PVS` (0xC)**, confirmed two
independent ways: `Unlinker --list mp_nuketown_2020.ff` prints `clipmap`, which is
index 12 of `GameAssetPoolT6`'s name table, and T6's zone code declares
`asset clipMap_t AssetClipMapPvs`.

This is invisible to a round trip, because OpenAssetTools funnels both asset types
into a single pool — the zone links and unlinks cleanly either way. The game does
not: the asset type in the zone's asset list decides which pool the clipmap lands
in, and the engine's lookup for the type it expects then misses. Every map built
before this fix declared its collision in the wrong pool.

## What a loadable BO2 world actually contains

Measured across six stock BO2 maps (`mp_carrier`, `mp_dockside`, `mp_express`,
`mp_hijacked`, `zm_highrise`, `zm_transit`) plus `mp_nuketown_2020`:

### Lightmaps

* T6 sets `lightmaps[i].primary = nullptr` and uses only `secondary`. The world
  compiler's comment claiming this is confirmed by real data.
* T6 lightmap atlases are **always 3072 tall**; width is 512 or 1024.
* T5 atlases are `primary` {1024,2048}×{2048,1024}, with `secondary` at half the
  primary's width and `secondaryB` at half again.
* **Only T5's `*lightmap0_primary` carries pixels.** Verified by dumping:
  `_lightmap0_primary.dds` is 1,048,704 bytes — exactly 1024×2048 DXT1 plus a
  header. `secondary` and `secondaryB` have neither a `loadDef` nor a loose `.iwi`.
* Image pixels live in `GfxTexture.loadDef`, never in `GfxImage.pixels`
  (`set condition pixels never`), so `baseSize` and `loadedSize` reading zero
  means nothing. OpenAssetTools sanitises the `*` in these names to `_`.

So baked lighting **can** be shipped — a stock BO2 map carries its lightmap as a
contained image asset — but not by copying: the atlas has to be repacked into a
3072-tall canvas and every vertex's `lmapCoord` rescaled to match.

### Light grid

| | T5 (6 maps) | T6 (6 maps) |
|---|---|---|
| `colorCount` | 32,001–52,001 | **0** |
| `coeffCount` | n/a | 47,408–65,536 |
| rows | 161–1,728 | 54–559 |
| `offset` | n/a | 0, 12 or 25 |

**No stock T6 map uses the colour array.** The world compiler writes
`colorCount = 0x1000` colours with `coeffCount = 0` and notes "we use the colours
array instead of coeffs array" — a path no shipped map exercises, so its light
grid must be treated as unverified rather than working.

Helpfully, `GfxCompressedLightGridColors` is `char rgb[56][3]` in **both** games
and `GfxLightGridEntry` is four bytes in both (T5's `needsTrace` is T6's
`visibility`), so the source data is portable; what is needed is a colours → SH
coefficients conversion.

### Sun, fog and placed lights

These port almost exactly, which was not expected:

* T5's `SunLightParseParams` holds a `GfxWorldSunColor`; T6's holds a
  `GfxWorldSun` **plus** a `GfxWorldFog` and `fogTransitionTime`.
  `control`, `angles`, `ambientColor`, `skyColor` and `exposure` are the same
  field; T5's `sunDiffuseColor`/`sunSpecularColor` are T6's `sunCd`/`sunCs`. Only
  T5's `groundColor`, `sunShadowSampleSizeNear` and `skyboxHDRScale` have no home.
* `ComPrimaryLight` differs by four fields out of ~25: T6 adds `useCookie`,
  `shadowmapVolume`, `dAttenuation` and `roundness`, and drops `specularColor`
  and `attenuation`.
* Surface `lightmapIndex == 31` means "no lightmap" in both games.

### Visibility

Every stock BO2 map has 14–103 cells and 100–482 portals. The world compiler emits
one cell and no portals, so world surfaces are frustum-culled but never occluded:
standing in a corridor still draws the rooms behind its walls.

The static models are no longer in that position. The compiler used to put all of
them in a single AABB node whose bounds were the whole map, which cannot reject
anything — every placed model was tested individually, every frame. That is
survivable for the couple of hundred an entity list yields and is not for the ~7,000
a real source world places, so the linker now builds a median-split tree over them.
On mp_area51: 511 nodes, 256 leaves of ~28 models, median leaf spanning 0.4% of the
world diagonal.

Two details of `GfxAabbTree` are easy to get wrong. Both were established from Black
Ops' own trees rather than assumed:

- `childrenOffset` is a **byte** offset **relative to the node itself** — not an
  element index, and not absolute. Read relatively, mp_area51's 868-node cell tree
  comes out well formed, every node claimed as a child exactly once and none
  orphaned. Read absolutely, 802 of its 868 nodes are unreachable.
- a node's surfaces are a **contiguous range** (`startSurfIndex` + `surfaceCount`),
  while its models are an **explicit index list**. Giving the surfaces a tree
  therefore means reordering them, and their order is what the geometry pass batches
  draw calls by — which is why only the models are organised here.

### Collision differences that would break a naive write

T6's `clipMap_t` is not laid out like T5's:

* planes, materials, brush sides, brushes and leaf brushes are grouped into a
  `ClipInfo`, which submodels can point at individually (no stock map does, and
  stock `pInfo` is *not* `&info`);
* brush bounds and contents live in `brushBounds` (as **midPoint/halfSize**) and
  `brushContents` arrays **parallel** to the brush array as well as inside each
  brush — measured agreement between the two copies is exact, so both must be
  written consistently;
* `triIndices` is an array of triangles, so its count is `triCount`, not
  `3 × triCount`;
* `CollisionPartition` has no borders at all, and there is no border array.

One more shared trap: `triEdgeIsWalkable` is `((3 × triCount + 31) / 32) × 4`
**bytes of bitfield**. Reading it as one byte per edge overruns by 8×.

## What ships today

The map's own geometry is compiled into the world. `convert/world_geometry.py`
reads the package and `bo2/native_world.py` emits it:

* **`map_gfx.gltf`** — 134 primitives, 154,609 triangles, 234,312 vertices for
  mp_area51, in 11.5 MB.
* **`map_col.gltf`** — the source map's own collision triangle soup, 15,814
  vertices and 22,052 triangles in 852 KB.

Three design points, each forced by something measured:

**Group by material, compact vertices per group.** `BSPCreator` sets
`indexOfFirstVertex = vertices.size()` and then appends every vertex of the
primitive, so it never shares vertices between primitives. Grouping by
(batch, material) would therefore duplicate a shared batch once per material using
it. Grouping by material alone and emitting only the vertices each group touches
gives a **1.00× duplication factor** — 234,312 vertices in, 234,312 out.

**World materials resolve completely.** 616 source names collapse to 134 real
materials: 134 are plain `wc/...` names present verbatim, and all 482 layered
`*N(wc/base:wc/decal)` names have their base layer converted. Only decals and
blend layers are lost. They have to be declared in
`world.extras['world_materials']` and linked in `build_graph`, or the dependency
closure never converts them and every surface silently loses its material.

**A collision file is mandatory, not optional.** With no `map_col` the compiler
derives collision from the graphics glTF, and `ClipMapLinker` rejects more than
65,535 collision vertices — so emitting a real world without collision converts a
working build into a failing one. codport refuses the whole thing and falls back to
the reconstruction rather than shipping half of it.

**And the collision file must carry the entities.** This one is easy to get wrong
in a way that produces no error until the very end. `BSPCreator::addNodeToBSP`
skips every node with a `classname` while parsing the *graphics* file — only
`script_brushmodel_gfx` survives — and likewise skips `spawnpoint`, `zone` and
`spawner`. Entities are read from the **collision** pass. With no `map_col` the
compiler parses the graphics glTF a second time as collision, and that second pass
is the only reason entities ever arrived.

Adding `map_col.gltf` removes it. Writing collision geometry alone therefore drops
worldspawn, every spawn point, every xmodel's collision and
`mp_global_intermission` — and the compiler then refuses outright with *"Map does
not contain a mp_global_intermission class"*. So `map_col` carries a copy of every
non-mesh node, and its mesh 1 is the xmodel bounds marker because placement nodes
reference it by index. Lights are the mirror case: read only from the graphics
pass, so the `KHR_lights_punctual` block travels with both.

## A limit that stops every large map, and has nothing to do with collision size

`BSPCalculation::splitTree` builds the clipmap's BSP tree by halving the world
bounds until every edge is under a fixed 512-unit leaf size — eagerly, in the
constructor, *before a single collision object is inserted*. The node count
therefore depends only on how large the map is.

mp_area51 measures 82,435 × 113,664 × 2,601 units, which needs roughly 214,000
leaves against a 16-bit node index. The linker stops with `exceeded 0xFFFF nodes in
clipmap`, and simplifying or decimating the collision cannot help — the tree is the
same size either way. Every large map hits this.

`chooseMaxNodeSize` now starts at 512, leaving maps that already fit untouched, and
doubles until the tree fits the budget; mp_area51 links at 2048. A coarser tree
puts more partitions in each leaf and costs slightly more work per trace. It does
not change what the collision is.

## The result

A Black Ops II fastfile containing the source map's own world now builds:

```
Collision leaf size raised to 2048 units so the clipmap tree fits its 16-bit node index
Building zone "mp_area51"
Created zone "mp_area51"                       4,420,672 bytes, exit 0, 891 assets
```

Unlinked again and validated, it round-trips exactly:

| | BO1 source | BO2 output |
|---|---|---|
| vertices | 234,312 | 234,312 |
| indices | 463,827 | 463,827 |
| triangles | 154,609 | 154,609 |
| bounds | −41728.0156 … 62720 | identical |
| collision triangles | 22,052 | 25,518 (soup + plates) |

Surfaces regroup from 6,217 to 134 because they are emitted one primitive per
material. **This has not been loaded in the game yet.**

Measured fidelity for mp_area51 after all of the above, from a normal
`codport convert` run that reached `Observed stage: linked`:

| | before | after |
|---|---|---|
| World | 35% | **75%** |
| Collision | 15% | **45%** |
| Geometry | 95% | 92% |
| Overall | 80% | **82%** |

Geometry drops three points because LODs whose skeletons disagree are dropped. That
is a real cost, reported rather than hidden.

## The gap that decided playability (superseded 2026-09-15; not yet walked in game)

This section used to say that the world backend accepted only axis-aligned box
brushes, so walls were visible but not solid, and that floor plates were merged
into the collision mesh as a stopgap. Both statements are out of date. Evidence
for what follows is in `docs/SESSION_2026-09-15_NOTES.md` §3–3i.

- **The source map's own convex brushes are ported.** A side-car
  (`codport/bo2/brushes.py`, layout v2) carries planes, sides, axial flags and
  polytope vertices. The fork's `ClipMapLinker` writes them into `clipMap_t`,
  verts included. Black Ops stores verts on 11,786 of 11,819 brushes, and stock
  Black Ops II on almost all of its own. The earlier comment that the source had
  none was wrong.
- **Only world brushes enter the world tree.** The brush array ends in 485
  brush-model brushes (triggers, glass, script brushmodels) stored in *local*
  space. In the world they placed two map-wide `trigger_hurt` volumes around
  every spawn point: the "trapped in a box" bug. They now travel with their brush
  models, which get their real brushes instead of a box.
- **Floor plates are omitted** when brushes are ported. 1,527 of 1,733 had points
  in open air.

Verified offline on the installed build (v19) against the source clipmap,
queried the way the engine walks it:

- spawns in player-solid collision: 0 of 256 (source: 0);
- path-node hulls blocked: 17 (source: 17);
- 445 short routes: 0 port-only barriers, 0 port-only missing walls;
- floor height within 4 units at 564 of 576 nodes (the other 12 have no floor in
  either).

**Prop collision (v21, installed; not yet walked in game).** A Call of Duty static
model collides through its xmodel's collision surfaces, `collSurfs`: triangle meshes
that have the same layout in Black Ops and Black Ops II.

- *Evidence from both games.* Every clip static model of mp_area51 (4,744) and of stock
  mp_nuketown_2020 (1,712) uses a model that has them, and collmaps are only physics
  shapes. The surfaces are mostly non-convex and total 406,069 placed triangles, so they
  can be neither brushes nor soup.
- *How the port carries them.* They travel on the ported xmodels (fork loader +
  `ModelConverter._source_collision`). The linker lists only placements whose model has
  them, with the model's contents, as stock does.
- *Scripted props.* Props that were script_model entities in the source stay visual only.
  Their solidity depended on the entity, and making them static added two barriers the
  source does not have.
- *v21 offline audit against the source, props included:*
  - 4,744 = 4,744 placements, with 393,519 = 393,519 placed prop triangles;
  - 0 port-only route barriers or missing walls;
  - world brushes 11,334 = 11,334, now including the three map-edge sky brushes the old
    soup-only tree bounds had missed.

Still missing:

- dynamic entities (physics props, brush dynEnts);
- collision for the 194 entity props, which were script_models in the source;
- confirmation in game that the engine accepts the carried collision surfaces.

## A link failure the world exposed

Emitting the real world placed 194 xmodels, and four of them refused to load —
which fails the entire link, so no fastfile was produced at all. codport's own
finding said only `Could not load asset "p_a51_crate_metal_01" of type "xmodel"`.
Running the Linker by hand gave the real reason:

```
Cannot load xmodel "prop_suitcase_bomb": Model "..._lod2.glb" for lod "2" has
different bone names compared to lod 0 (Index 0: tag_origin != root)
```

`LoaderXModel::VerifyBones` compares each LOD's bone **count and ordered names**
against LOD 0 and rejects the whole model on the first mismatch. Black Ops names a
prop's skeleton per LOD — `p_a51_air_dam_lod0_skel` against `..._lod1_skel` — and
sometimes omits it from a distant LOD entirely. **Eight of mp_area51's 44 converted
models** hit this.

Renaming the bones to match was tried first and does **not** work: the LODs differ
structurally, not just in labels. `p_glo_bomb_stack` LOD 0 has no skin and one
skeleton node; LOD 1 has a skin plus two skeleton nodes, and its mesh nodes
reference no skin at all. After relabelling, the loader still reported
`Index 0: root != p_glo_bomb_stack_lod0_skel` — it derives a bone the renamer never
touched.

`convert/models.py::_align_lod_skeletons` therefore fingerprints each LOD as
`(has_skins, ordered names of every node without a mesh)` — deliberately stricter
than the loader's own derivation — and **drops** any LOD that differs from LOD 0.
Every model keeps its full-detail LOD 0; a handful lose far-distance levels. Being
too strict costs a little draw distance, being too clever costs the whole fastfile.

Two lessons worth keeping. **Run the Linker manually to get the real error** — the
captured line named neither the LOD nor the bones. And **load all five zones**
(`common_mp`, `common_zm`, `code_post_gfx_mp`, `code_post_gfx_zm`, `common`) when
you do: with fewer, `$white` is missing, `mc/clip_weapon` fails first, and it masks
the actual problem.

## Brush entities

Triggers, volumes and script brushmodels were skipped with the stated reason "the
source brush geometry is inside a BSP that cannot be read", which stopped being
true. The world package carries every brush model's bounds, and on mp_area51 **304
of 330 brush entities name a valid brush model** — the other 26 are
`trigger_radius`, which has no brush at all, just a radius.

The backend builds a brush from the bounding box of whatever vertices a node's
mesh carries, so each becomes an eight-corner box. Two details matter:

* the package's brush-model bounds are **already local to the entity origin**,
  which is exactly the space brush vertices are stored in, so they transfer
  directly;
* a brush-class node must **not** keep its `model "*N"` key — the compiler errors
  out if it does — so the key is deliberately dropped.

Only classes the backend actually builds a brush for are emitted:
`script_brushmodel`, `info_volume` and `trigger_*`. A `glass` entity names a brush
model but is not one of them, so emitting it would leave a dangling model
reference; those stay dropped, for the reason recorded in `add_entities`.

The brush entities go into `map_col.gltf` only. Their visible surfaces are already
part of the world geometry, so nothing is lost by leaving them out of the graphics
document — but that also means a door built as a moving brushmodel has its surfaces
baked into the static world and will not move.

Each box uses eight shared corners rather than twenty-four, because the clipmap
stores its total brush vertex count in a `uint16` **with a cast and no check** —
overflowing it would truncate silently and hand the engine a wrong count. A guard
stops emitting before that can happen.

Verified on mp_area51: all 306 emitted — 203 `trigger_multiple`, 43
`script_brushmodel`, 26 `trigger_radius`, 24 `trigger_damage`, 8
`trigger_use_touch`, 2 `trigger_hurt` — and the fastfile builds at 4.24 MB.

## Baked lighting

Broken in four independent places, all of which had to be fixed before any of it
could show:

1. **The compiler threw the UVs away.** `loadDrawData` wrote
   `packLmapCoord(0.0f, 0.0f)` for every vertex, so every surface sampled one texel
   of the lightmap. No bake could ever have appeared, however good.
2. **The glTF had nowhere to carry them.** `TEXCOORD_1` added to
   `JsonMeshPrimitivesAttributes`, `lmapCoord` to `BSPVertex`, and an accessor in
   `BSPCreator` that defaults to zero so hand-authored maps are unaffected.
3. **The compiler asked for the wrong image.** `loadLightmapData` hardcoded
   `,$gray`; it now prefers `lightmap_<map>` and falls back only when absent.
4. **The pipeline silently dropped the lightmap.** `_is_compiler_generated` matches
   the `lightmap` marker, and image conversion skipped it — a rule written when
   GfxWorld could not be rebuilt, whose stated reason ("used only by GfxWorld,
   which cannot be rebuilt for Black Ops II") had since expired.

That fourth one is the one worth remembering. The image was extracted, registered
in CODIR, linked into the dependency graph and correctly named — and then dropped
one stage later, with no error anywhere. Only round-tripping the finished fastfile
caught it.

Result in the shipped file: `lightmaps[0].secondary` is `lightmap_mp_area51` at
1024×2048 (was `,$gray` at 0×0), with **233,113 of 234,312 vertices (99.5%)**
carrying real lightmap coordinates inside [0,1].

**Open question, answerable only by looking:** Black Ops ships three lightmaps per
set and only `primary` (1024×2048) has pixels, while Black Ops II samples only its
`secondary` slot. The port feeds BO1's primary into that slot with the UVs
unchanged. If both use the same normalised layout it is correct; if primary is
packed as two half-width pages it will be visibly doubled.

## Triangle winding and the sky (2026-09-15)

**Winding.** In index order, a stock world triangle turns *clockwise* about its own
vertex normals. The area-weighted share that turns counter-clockwise is 0.0000 on
every stock world measured: 6 Black Ops and 9 Black Ops II, render and collision
alike (stock Black Ops II collision floors: 0.0001–0.057 of floor area faces up).
glTF is counter-clockwise, and `BSPCreator::RhcToLhcIndices` swaps two corners on
load, while `RhcToLhcCoordinates` is a rotation, not a mirror.

codport v5–v24 wrote source index order straight into glTF, so every world and
collision triangle arrived inside out (share 1.0000). The engine culls back faces,
so the ground seen from above and walls seen from outside did not draw (mp_area51
and mp_nuked v23 in game). `WorldGeometryBuilder` now emits (a, c, b) for graphics
and collision. The shipped-output audit blocks any world whose share exceeds 0.5
(`check_world_winding`).

When reading a stock Black Ops II dump, note that `firstVertex` is not the vertex
base. `vertexDataOffset0 / 36` decodes 8–15% of stock surfaces inside their own
bounds, and the rest use a mapping not yet understood. Surfaces are only counted
once they decode inside their bounds.

**Sky.** Black Ops draws six `wc_sky` surfaces: a 12-triangle box on the world
bounds. Black Ops II worlds carry none (0 of 4 surveyed) and draw the sky through
`sky.boxModel`, so the port leaves them out.

GfxWorld `sky.startSurfs` are **not** indexes into `dpvs.surfaces`. On mp_area51
they are 893–898, which in the surface array are hangar walls, while the sky is
5452–5457. Reading them as indexes removed 141 wall surfaces in v24. Sky surfaces
are identified by source technique set, and `startSurfs` only cross-checks the count.

## Collision surface types and script_models (2026-09-15)

**Soup materials.** A clipmap's triangle soup takes its surface and content flags
from `clipMap.materials`, through the collision AABB tree. Each leaf names a
material and a partition, and the partition names a run of triangles.

Brush sides store their own flags and always carried across exactly. The soup did
not. codport wrote it as one glTF primitive with one plain material, so mp_nuked
v26 shipped 2 clip materials, and all 10,608 of its AABB nodes named material 0.
The source has 394 materials, 48 of them used by the soup; stock mp_nuketown_2020
has 704, with 164 used.

With no surface type, footsteps and bullet penetration have nothing to go on.
That fits the in-game reports of gliding and of shooting through things.

Now each soup triangle keeps its source material. Coverage through leaves and
partitions:

* mp_nuked: 7,492 of 7,492 triangles;
* mp_area51: 22,016 of 22,052;
* no triangle belongs to two materials.

`build_collision` writes one glTF material per source clip material, with
`extras.surfaceFlags` and `extras.contentFlags`. The fork's
`BSPCreator::LoadMaterials` copies those onto the clip material unchanged.

Content flags are not forced solid. Most soup triangles carry no SOLID bit: 5,595
of source mp_nuked's 7,492 (carpet and sand are `0x2080`), and 27,843 of stock
mp_nuketown_2020's 37,480, astroturf and sidewalks included.

**script_models are entities.** Black Ops II's `_gameobjects::main` deletes every
entity whose `script_gameobjectname` does not name the running gametype, and the
gametype scripts find their objects by targetname. Up to v26, codport baked every
script_model into the world as a visual-only prop, with no entity and no collision.
The S&D bomb stacks, HQ crates (`mp_supplydrop_hq`), briefcase bombs and CTF flags
then stood in every mode.

A script_model is now emitted as an entity with its `model` and every source key.
One whose model did not convert is dropped, because an entity naming a missing
xmodel fails the link. misc_models are still placed as world props.

## Still missing

Nothing below is blocked on unknown format details. Each is defined work against
structures that have been read out of real files.

1. **Real brushes** in `ClipMapLinker`, with the parallel bounds/contents arrays
   filled — the walls. Biggest gameplay win available.
2. **Light grid conversion** from T5 colours to T6 SH coefficients, plus real rows
   and entries instead of a single synthetic row. This is what lights *models and
   players*, as distinct from the world surfaces the lightmap covers.
3. **Cells, portals and a dpvs node tree**, so the map has visibility at all.
4. **Primary lights** into `ComWorld` (the field mapping above is known).
5. **Reflection probes** — both games reference `*reflection_probeN` images and
   they extract, so this is a carry rather than a rebuild.

## Reading the output yourself

```
tools\oat-world\Unlinker.exe --include-assets gfxworld,clipmap,comworld,mapents \
    --skip-obj -o <out> "<game>\zone\common\<map>.ff"
```

Then:

```python
from codport.formats.worldpkg import WorldPackage
pkg = WorldPackage.discover(r"<out>")[0]
print(pkg.summary())
print(pkg.validate())        # empty list means consistent
```

Two operational notes: `Unlinker` **exits 0 even when it cannot find the
fastfile**, so never trust the exit code alone; and BO1 map fastfiles live in
`zone\common\`, not `zone\English\`.
