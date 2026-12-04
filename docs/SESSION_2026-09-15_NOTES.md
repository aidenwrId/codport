# Session notes — 2026-09-15 overnight (offline only; no game launched)

Durable working notes. Every claim here names its evidence. "Confirmed" means
reproduced from files on disk this session; "hypothesis" means not yet proven.

## 0. Recovered state

* Last real working session: transcript `8dd97458…` (ended 05:17 UTC on a usage
  limit mid "diff everything in GfxWorld against stock").
* Installed `usermaps\mp_area51\mp_area51.ff` SHA256 `4567B6D1…0340` ==
  `projects\mp_area51_v17\bo2\zone_out\mp_area51\mp_area51.ff` == v16 output.
* `tools\oat-world\Linker.exe` / `Unlinker.exe` hashes == `vendor\oat-src\build\bin\Release_x86`
  (12:51 build). `tools\oat-world\ImageConverter.exe` is an OLDER copy than the build output.
* Backup checkpoint before any edit: `backups\checkpoint-20260915-021906\`
  (codport, tests, docs, build_tools, tools\oat-world, Build/Install scripts, OAT
  fork tracked diff + modified + untracked files).
* Crash sidecars in `%LOCALAPPDATA%\Plutonium\crashdumps`:
  | time | build installed | EIP | last gsc pos |
  |---|---|---|---|
  | 00:11 | v12/v13 | 0x00786216 | dex_core::dextogglewatcher |
  | 00:24 | v14 | 0x004E9F2B | tdm::onspawnplayer ("undefined is not an object") |
  | 00:48 | v14 | 0x004E9F2B | _healthoverlay::playerhealthregen |
  | 01:11 | **v17 (current)** | **0x00786216** | _healthoverlay::playerbreathingsound |
* Plutonium console.log for the v17 session: `sv_cheats 1` then `noclip` x4, then the 01:11 crash.
* User screenshot `Desktop\Screenssdfsdfsdfhot_4.png` (v17): no world geometry or sky at all
  (black void); xmodel props draw; several props render flat white.

## 1. CONFIRMED — black world / black sky / white props

**Root cause: 26 of the 69 technique sets the zone references are not contained in any
zone Plutonium has loaded when an MP map runs.** They are written as `techniqueset,,name`
references, so at runtime every material using one has no techset.

Evidence (`%LOCALAPPDATA%\codport\reference\t6\lists\*.txt`, from `Unlinker --list`):
* All 14 `wpc_*` world techsets: contained in NO MP runtime zone
  (code_pre_gfx_mp, code_post_gfx_mp, common_mp, common_patch_mp, patch_mp, dlc0_load_mp).
  `mp_nuketown_2020.ff` contains 26 `wpc_*` techsets — stock maps embed their own.
* `mc_skycubemaphdr_1f117w7u` (sky): only in map zones.
* 8 `mc_*`, 2 `mlv_*`, `sw4_2d_compass_map_static_*`, `effect_1w3e5wf8`,
  `flamethrowerfx_*` likewise.
* Props that DO draw use techsets that `common_mp`/`patch_mp`/`code_post_gfx_mp` contain.

Why the pipeline shipped it: `pipeline._convert_materials` always emits techsets as
references ("resolved from the game's own fastfiles"); the DB learns techset names from ALL
introspected zones including `mp_nuketown_2020` and `zm_transit`; the OAT linker does not
verify techset references. `Toolchain.LOAD_ZONES` also includes `common_zm`,
`code_post_gfx_zm`, `common.ff`, which MP never loads, so the `linkable_*` sets are not a
runtime-availability test for MP maps.

The old rule "never embed a shared techset" is only true for techsets that also exist in a
runtime zone (override). Stock maps embed their map-local techsets under original names.

OAT facts: `LoaderTechniqueSetT6` loads `techniquesets/<name>.json` + `shader_bin/*.cso`
(same format `TechsetDumperT6` writes). Raw loaders run before `GlobalAssetPoolsLoader`.

## 2. CONFIRMED — renderer crash at 0x00786216 (walking/turning)

Not a DestructibleDef accessor (previous diagnosis was wrong; that fix did not stop it).
Disassembly from the full dump (`tools/diagnostics/minidump_triage.py`):
* `0x77EE70` takes `(drawSurf >> 12) & 0xFF`, compares with source state `+0x1A74`, calls `0x786960`.
* `0x786960` indexes a 0x160-byte light table; for type != 1 (not sun) passes
  `light+0x150` (GfxLight::def) to `0x786210`, which does `mov eax,[eax+4]` with eax = 0.
* Call chain passes through d3d11.dll / nvwgf2um.dll: it is the draw path.

Data: shipped GfxWorld `primaryLightCount = 2`, but the ported light grid (copied verbatim
from T5) has **2,697 entries naming primary lights 2..26** (T5 has 27 primary lights).
Light 3 (651 entries) is at (-1707, 1471, -247) — the same position as the earlier
MakeMixerLight failure. Stock nuketown: entries only name indices < its 18 lights, or 255.
Index 0 returns early in `0x786960`, so 0 is safe.

## 3. CONFIRMED — collision deviations from source / stock

* **Brush verts dropped.** T5 source: 11,786/11,819 brushes carry verts (95,796 total).
  Stock T6: nuketown 9,250/9,284, raid 7,780/7,826, hijacked 6,724/6,764, dockside 5,456/5,517.
  Port: 0 verts on every world brush (ClipMapLinker comment claims the source has none — false).
  T6 behaviour for sides>0 & verts==0 is unverified; stock almost never does it.
* **Content bits match between T5 and T6** (brush contents histograms share the same values:
  0x2080, 0x1, 0x8000001, 0x8031640, 0x8030200, 0x8030600, 0x8000400, 0x9000000). Copying is fine.
* **Script brushmodels collapsed to solid AABB boxes.** Source: 43 script_brushmodels made of
  real brushes with clip contents (0x8030200 x19, 0x8031640 x16, …). Port: one box each over
  the brush model's bounds, contents 0x1. Candidate for "trapped in a box" / invisible walls.
* Triggers: source trigger submodels already carry 0x8000001, so cmodel contents on triggers
  are not by themselves the barrier (entity contents are set at spawn).
* **1,733 fabricated floor plates** from path-node clustering are still merged into collision
  (added when brushes could not be emitted). Now redundant and a candidate for barriers.
* **Static models:** port marks all 7,158 placements collidable (`contents = 1`); source
  clipmap lists 4,744 collision static models. Port xmodels carry no collmaps.
* Source dynEnts (1,093 physics props, 16 brush dynents) are not ported.

## 3b. CONFIRMED — "trapped in a box": brush-model brushes written as world collision

* T5 brush array = 11,334 world brushes (reachable from leaves the clip node tree
  reaches) + a contiguous tail of 485 brush-model brushes (triggers, glass, script
  brushmodels, 16 brush dynEnts) stored in LOCAL space. Proven by node-tree
  reachability: 6,489 leaves reached; leaf 0 and submodel leaves 6490..6809 not.
* Leaf-brush-node semantics (measured): count>0 lists brushes; otherwise children at
  `i+childOffset[k]`; a count of -1 also owns a straddle subtree at `i+1`
  (1 orphan of 19,890 nodes vs 3,010 orphans without the `i+1` rule).
* `collect_brushes` copied all 11,819 and the linker put all of them in the world
  tree. Two tail brushes are `trigger_hurt` kill volumes ±41,216 x ±56,832 x ±1,668
  and ±3,849, contents 0x8000001. In local space they cover the playable map.
* Offline engine-style point query: shipped v17 — **259 of 259 spawns** have their
  body inside player-solid brushes. Source T5 — **0 of 256**. Source world brushes
  only, brute force — 0 of 256.
* FIX (codport): `brushes.world_brush_indices` + `collect_brushes` keep world brushes
  only; brush-model brushes travel as source models (side-car v2) for their entities.

## 3c. CONFIRMED — floor plates are fabricated barriers

* 1,733 plates (128x128) still merged into collision. Against source collision
  (world brushes + soup), 1,527 have at least one sample point in open air above a
  lower floor (they extend past ledges/over drops); only 206 lie fully on real floor.
* Without plates, 557 of 576 path nodes have real floor within 64 units; the other 19
  stand on props (M35 truck bed, sandbags, crates) whose collision is source static
  model collision that the port cannot yet carry.
* FIX (codport): plates omitted when filtered world brushes are emitted.

## 3d. CONFIRMED — brush verts mean the same in T5 and T6

T5: 4,279 brushes with sides, verts inside bounds 100%, satisfy planes 98.7%, vert AABB
== brush AABB 99.9%. Stock nuketown: 100% / 98.6% / 99.8%. 48% of those brushes'
AABB corners are outside their planes (an AABB-only treatment oversizes them).
FIX (OAT fork): side-car v2 carries verts; ClipMapLinker writes them (numBrushVerts
no longer truncated to uint16).

## 3e. T6 world shader reads a 3-page lightmap (disassembly)

`ps_pimp_shader_lmap_353f0d80` (stock `wpc_lit_sm_r0c0n0s0_1zzj1138`, technique 4):
samples lightmapSecondary at (u, v/3), (u, v/3+1/3), (u, v/3+2/3):
page 0 = ambient rgb/(a+1e-6); page 1 = directional colour rgb/(a+1e-6);
page 2 = direction rgb*2-1. Output = albedo^2 * (ambient + dirColour*N.L) + probe
specular, * hdrControl0.x, then sqrt. So stock heights 3072/1536 are 3 x page height.
The port ships BO1's single 512x2048 "secondary" with unchanged UVs: it will be
sampled as three unrelated bands. Needs a real repack; not yet done.

## 3f. CONFIRMED — Black Ops lightmap encoding (from BO1's own world shader)

T5 techsets are now dumpable (new `TechsetDumperT5`, D3D9 bytecode). `wc_l_sm_r0c0n0s0`
technique 10, `pimp_shader_lmap_5b45612b` (ps_3_0):
* secondary 512x2048 R5G6B5 = two pages at (u, v/2) and (u, v/2+1/2): r,b chromaticity,
  g = tangent-space direction x / y. secondaryB 512x1024 = two 16-bit words:
  Ia = low*31.875, Id = high*31.875. colour = I*(4r, 2(1-r-b), 4b).
* diffuse = ambient*occ(bump) + directional*saturate(dot(d,bump)*k+k), k = e^-|d|^2*0.6+0.4.
* primary 1024x2048 DXT1 green-only is sampled ONLY by sun/spot techniques (11-13):
  baked primary-light visibility. Reported "zero red/blue" is the encoding, not a
  decoder failure. The previous "secondaryB mean (3,9,0)" decoded 16:16 as RGBA8 —
  wrong format.
* T6 technique 5 (`pimp_shader_lmap_49f7ec67`) multiplies sunDiffuse by page 2 alpha.
FIX: `codport/convert/lightmap_t5.py` builds a 512x3072 T6 atlas: page0 = ambient +
directional*k (exact for surfaces without normal maps), page1 = 0, page2 alpha =
primary visibility averaged 2x2. Real mp_area51: page0 median luminance 0.92, 282,567
HDR texels (>1), worst 8-bit rgb/a encode error 14% in very bright texels.
Loss: baked light no longer follows normal-map detail.

## 3g. VERIFIED on the shipped v18 fastfile (offline audit, `tools/diagnostics/audit_build.py`)

* 29 embedded techsets: JSON + shader bytes identical to donor dumps.
* Light grid: 0 entries naming a missing primary light (v17: 2,697).
* Collision vs source (collision-tree mode both sides): spawns in solid 0/256 (v17
  256/256); path-node hulls blocked 17 = source 17; routes 364 clear / 81 blocked,
  0 port-only barriers, 0 port-only missing walls; floors within 4 units at 564/564.
* Port world brushes 11,331 vs source 11,334: three map-edge sky brushes (0x800) lie
  outside the soup-derived tree bounds. Not player-solid; open.
* One FATAL left in v18: `flamethrowerfx_color_distort_overlay_bloom_7287q544` exists only
  in `code_post_gfx_zm`. FIX: donor search now includes non-runtime shared zones.

## 3h. v19 — built by the packaged exe, audited, INSTALLED (03:47)

* Conversion: `dist\codport\codport.exe convert … --project projects\mp_area51_v19 --profile full`,
  exit 0, no FATAL/ERROR findings. `WORLD_LIGHTMAP_CONVERTED` (512x3072 atlas),
  `TECHSET_EMBEDDED_MAP_LOCAL` 30 (flamethrowerfx now included), plates omitted,
  485 submodel brushes kept out of the world. Log: `%LOCALAPPDATA%\codport\work\convert_v19_packaged.log`.
* Offline audit (`projects\mp_area51_v19\reports\output_audit.json`): ok, 0 blocking.
  sha256 `90e47746c811938b73e95b2c33ad82aeaa2986a085e6798c690cfbc466d39a5f`, 12,157,376 bytes.
  30/30 techsets identical to donors; 0 references outside the runtime zone set; 0 entity
  keys naming unavailable assets; light grid 0 bad entries (2 primary lights); lightmap
  512x3072 (height divisible into 3 pages); collision vs source: spawns in solid 0/256,
  path-node hulls 17=17, routes 364/81 with 0 port-only, floors 564 within 4 units.
* Lightmap IWI in zone_raw: 6,291,520 bytes, header w=512 h=3072 RGBA, no mips.
* Game/launcher processes: none (checked 03:47:41). Installed with
  `Install-ToPlutonium.ps1 -Project projects\mp_area51_v19`. Installed ff sha256 == audited;
  1,153/1,153 loose images hash-identical to `zone_raw\mp_area51\images`.
* Rollback: full copy of the pre-v19 install (usermap folder incl. the v17 ff
  `4567B6D1…0340`, images and older `.bak-*`, plus `mods\codport_maps`) at
  `Desktop\My Projects\codport-backups\plutonium-before-v19-20260915-034546\`
  (1,180 files, byte count and ff hash verified). The installer also left
  `usermaps\mp_area51\mp_area51.ff.bak-20260915-034741` (= v17). The oldest `.bak`
  (`…-004936`) was MOVED into that backup folder first so the installer's keep-3 prune
  deleted nothing.

## 3i. Props are not solid — investigation (in progress)

* OAT `ClipMapLinker::loadXModelCollision` lists every placed prop with `contents = 1`,
  but notes T6 needs `xmodel->collmaps` and OAT generates none. Ported xmodels have none.
* Stock T6 maps DO use static-model collision: clipmap static models nuketown 1,712,
  raid 2,229, hijacked 1,492, dockside 1,921. Source mp_area51: 4,744 (of 6,964 placed).
* T6 `ClipInfo::numBrushes` is uint16 → 65,535 brush cap; mp_area51 uses 11,819.
* Plan: dump each collision placement's xmodel collision (T5 `collmaps` = PhysGeomList of
  `BrushWrapper` convex brushes / analytic geoms, and `collSurfs`) from the world Unlinker
  (`clip_smodel_collision.json`, new in ClipMapDumperT5/T6), then emit them as world-space
  world brushes (the brush path the oracle already verifies). Independent checks: transformed
  verts inside the clip record's engine-computed absmin/absmax; the 19 path nodes that stand on
  props gain a floor.
* Also in that OAT rebuild: world tree bounds include world brush bounds (three map-edge
  sky brushes were outside the soup-only bounds).
* OAT rebuilt 04:09 (msbuild exit 0). Installed to `tools\oat-world`: Linker `66DD46B3…`,
  Unlinker `FD1CA615…`; previous pair (`91C2ABCA…`, `27505269…`, = the v19 build) kept in
  `tools\oat-world\previous-build-20260915-pre-smodelcoll\`.
* MEASURED (new dumps `%LOCALAPPDATA%\codport\work\src_a51_c`, `t6_nuke_c`):
  - mp_area51 (T5): 4,744 collision placements over 234 models. **Every** one has
    `collSurfs`; only 494 also have `collmaps` (35 geoms in total: 27 brush, 8 analytic).
    56,191 collSurf triangles across the models.
  - Stock mp_nuketown_2020 (T6): 1,712 placements over 240 models; **every** one has
    `collSurfs`; only 114 also have `collmaps` (9 geoms). 74,767 collSurf triangles.
  - So static-model collision data is `collSurfs` in both games. OAT's comment that
    players need `collmaps` is contradicted by stock data (1,598 stock placements have none);
    the xmodels it tested had neither. collmaps are physics shapes.
  - clip placements match gfx placements by origin 4,744/4,744; inv(invScaledAxis) ==
    axis*scale (some transpose) for 4,683.
  - T6 gfx_smodels.bin stride is 140, but `worldpkg.SMODEL` is the 108-byte T5 layout:
    `read_static_models()` raises on T6 packages (latent; nothing reads T6 gfx smodels yet).

## 3l. Prop collision — collSurfs carried onto the ported models (built, not yet converted)

Measured with `collsurf_probe.py` on `src_a51_c` (T5) and `t6_nuke_c` (stock T6):
* Triangle corners: plane ∩ {svec·p − svec.w ∈ {0,1}} ∩ {tvec·p − tvec.w ∈ {0,1}}. With that
  sign 100% of corners lie inside each surf's recorded bounds (356 T5 surfs, 399 T6 surfs);
  with the other sign ~20%.
* Placement: `p = origin + inv(invScaledAxis.T) @ l` reproduces the engine's absmin/absmax
  exactly for 4,744/4,744 (T5) and 1,712/1,712 (T6); the other reading 60–75%. So the engine's
  static-model bounds are the collision surfaces' bounds.
* Surfaces are triangle meshes, mostly NOT convex (T5: 243 of 356 non-convex; T6: 274 of 399)
  → cannot be brushes. 406,069 placed triangles on mp_area51 (311,988 on nuketown) → cannot
  join the uint16-indexed collision soup.
* Every gfx placement of a collision model is in the clip list (4,744/4,744, 0 extra), so
  "model has collSurfs" == "placement collides". Model contents == OR of its surfs' contents
  (both games). boneIdx mostly 0 (T5 has some up to 52 on multi-bone props); collLod 0–3.
* Coverage: source world brushes+soup are solid at only 3,439 of 6,001 placed collSurf centroids
  (57%); stock nuketown 882/2,506 (35%) — stock relies on static-model collision for light posts,
  planters, kiosks, trees, carts, barricades. Uncovered on area51: chainlink fences, pipes,
  ceiling tiles, air ducts, roof vents, light posts, floodlights, catwalk turns.

Changes (all rebuild-surviving):
* OAT `JsonXModel.h.template` (T6): optional `contents`, `collSurfs[] {mins,maxs,boneIdx,contents,
  surfFlags,tris[[12]]}`. `LoaderXModel.cpp.template` (T6): builds XModelCollSurf_s/XModelCollTri_s,
  clamps boneIdx to the built skeleton (else 0), contents = JSON or union of surfs.
* OAT `ClipMapLinker::loadXModelCollision`: lists only placements whose built model has collSurfs
  (as stock); contents = model contents (was constant 1); placement bounds widened to cover the
  rotated collision boxes (were render-mesh only). Referenced stock models unchanged.
* OAT `ClipMapDumperT6`: `staticModelContents` histogram (placement vs model contents).
* codport `ModelConverter._source_collision`: reads the source package's
  `clip_smodel_collision.json` once, writes `contents` + `collSurfs` into each matching xmodel JSON.
  `native_world.add_world_static_models`: `WORLD_PROP_COLLISION_CARRIED` / `_LOST` findings.
* Oracle: `collsurf_vertices`, `static_model_triangles`, `ClipOracle.from_package(static_models=True)`;
  the output audit now includes props on both sides (port side read from the shipped fastfile)
  and warns if the port has <90% of the source's solid props.
* Build 07:20 msbuild exit 0. Installed: Linker `0827B6CF…`, Unlinker `246B191F…`; previous pair
  (`66DD46B3…`, `FD1CA615…`) in `tools\oat-world\previous-build-20260915-pre-collsurfs\`.
* Cumulative fork patch: `tools\oat-world\codport-oat-fork-20260915.patch` (48 files, 373,491 B).
* Tests: `tests/test_prop_collision.py` (6) — corner round-trip, placement convention, non-solid
  surfaces skipped, floor on a prop, converter payload, no-source-world. 44 targeted tests pass.
* Contents rule checked with the new dumper (`t6_nuke_d`, `v19_clip`): stock mp_nuketown_2020 —
  placement contents == model contents for **1,712/1,712** (0x1 ×1,345, 0x11 ×171, 0x2 ×150,
  0x3 ×40, 0x10 ×6). Installed v19 port — 7,158 placements all at 0x1 over models at 0x0, 340 listed
  models: structurally unlike stock, which is why its props are not solid.
* NOT verified: that the T6 engine accepts these collSurfs without error, or that players collide
  with them. The stock-data evidence says it is the engine's own path; gameplay decides.
* **v20** (packaged exe rebuilt 07:24, 615 tests; convert exit 0, no FATAL/ERROR): 13,879,744 B,
  sha256 `e8321eb9…54d1`. `WORLD_PROP_COLLISION_CARRIED` 4,744 placements / 234 models, 0 lost;
  234 xmodel JSONs carry 356 surfs / 56,191 tris (= source). Audit ok, 0 blocking: techsets 30 ok,
  refs ok (runtime set now lists ffotd_tu17_mp_147), entity refs ok, light grid ok, lightmap
  512x3072; shipped static models 4,774, contents == model contents for all, 0 listed models
  without surfaces; spawns 0/256, hulls 17=17, floors 564 within 4.
* **v20 NOT installed — 2 port-only barrier routes** (v19: 0). The shipped clip list has 4,774
  placements vs the source's 4,744: 30 port-only, 0 source-only. All 30 are source `script_model`
  entities that `add_static_models` places as static props (6 p_rus_door_white_left, 5 barrels,
  3 crates, 2 double doors, 2 blinds, air dam, huey engine, tool chest, 3 destructible air
  conditioners, 2 destructible vans). Removing exactly those 30 clears both barriers
  ((1330,-395)→(1462,-355) near p_a51_air_dam; (-454,210)→(-456,362) near a door, crates, tool
  chest). Fix: entity-derived placements stay visual only; static collision = the source clip list.
* FIX (codport, no OAT change): `WorldGltfBuilder.add_static_models` marks entity-derived prop
  nodes `codport_static_collision: false`; `build_collision` leaves them out of `map_col.gltf`
  (they still draw from `map_gfx.gltf`), so the linker's static-model list comes only from world
  placements, whose collision models are exactly the source clip list. Test:
  `tests/test_entity_props_collision.py` (2). Loss: those 30 script_model props do not collide
  (same as installed v19); in BO1 their solidity depended on the entity. v21 = this build.

## 3m. v21 — audited clean and INSTALLED (07:43); replaces v19

* Packaged exe rebuilt 07:36 (618 tests, PyInstaller, doctor OK). Convert exit 0, no FATAL/ERROR.
  `WORLD_PROP_COLLISION_CARRIED` 4,744 / 234 models; note "194 entity props are drawn but not
  static collision". 13,878,528 B, sha256 `2dc75b738678a2e1df89b8d91a82ef028f3fb304d41ba8f8c7f143335cf8ba00`.
* Audit (`projects\mp_area51_v21\reports\output_audit.json`): ok, 0 blocking, 0 warnings.
  Techsets 30 identical; references ok (runtime set incl. ffotd); entity refs ok; light grid ok;
  lightmap 512x3072. Static models: 4,744 placements (== source clip list), contents == model
  contents for all, 234 models all with collSurfs, 56,191 model tris.
  Collision vs source (both sides incl. placed props): world brushes 11,334 = 11,334 (**the
  three sky brushes are back** — v19 had 11,331); triangles 415,571 = 415,571; placed prop
  placements 4,723 = 4,723 and triangles 393,519 = 393,519; spawns in solid 0/256; hulls 17=17;
  routes 354 clear / 91 blocked, 0 port-only either way; floors within 4 units 564.
* Install: no game/launcher (07:42:53); v21 hash re-checked == audit; full backup of the v19
  install `Desktop\My Projects\codport-backups\plutonium-before-v21-20260915-074253\` (1,180 files,
  335,140,415 B, ff == v19 `90e47746…`); oldest `.bak` moved into it; installer exit 0; installed ff
  == `2dc75b73…`; 1,153/1,153 images hash-identical. v19 ff also kept in place as
  `usermaps\mp_area51\mp_area51.ff.bak-20260915-074255` (12,157,376 B).

## 3n. Staged mp_nuked (Documents\codport\mp_nuked_bo2_v20) — lightmap generalised

* Converted with the v21 packaged exe (`--profile multiplayer`, source `Desktop\nuked`): exit 0,
  no FATAL/ERROR, 10,520,000 B, sha256 `a75c23fc…b33b`. 1,384 props carry collSurfs (118 models),
  27 map-local techsets embedded, 5,890 brushes, plates omitted, light grid carried.
* Audit ok / 0 blocking: techsets, references, entity refs, light grid ok; static models shaped like
  stock (1,384, contents == model, 0 listed without surfaces); spawns in solid 2 = source 2; hulls
  4 = 4; floors 316/316; routes 0 port-only barriers but **8 port-only clear** (a wall/prop the
  source has); oracle prop placements 1,322 vs source 1,323 (−678 tris) → one solid prop missing.
* **Lightmap not converted**: `WORLD_LIGHTMAP_LAYOUT_UNCONVERTED` — its set is a 1024x1024 page
  (secondary 1024x2048 R5G6B5, secondaryB 1024x1024 16:16, primary 2048x2048 DXT1); the converter
  assumed mp_area51's 512x1024 page. Shipped 1024x2048 → sampled as three wrong bands.
* FIX (codport): `lightmap_t5.py` takes the page from secondaryB and checks the others against it;
  atlas = page wide, 3 pages tall. Tests 8 pass (2 new). **mp_area51's atlas regenerates
  byte-identical to v21's** (installed build unaffected); mp_nuked's set → 1024x3072, page0
  luminance mean 1.02, max encode error 6.7%.

## 3o. Collision-only props (staged mp_nuked) — fixed in the converter

* The missing solid prop is `t5_veh_movingtruck`: 1 clipmap static model at (148, 201, −5), 0 graphics
  placements. Its visuals are world surfaces (`wc/mtl_t5_veh_movingtruck_*`, MAT_WORLD_TECHSET), its
  collision a static model (contents 0x11, 747 tris). The port placed props from graphics placements
  only, so the model was never converted and the truck was not solid (8 port-only clear routes).
* Transform measured on mp_area51: `inv(invScaledAxis.T) == axis.T * scale` for 4,712 of 4,744
  paired placements (the 32 others share a model and rounded origin, so their pairing is ambiguous);
  scale from column norms == gfx scale exactly.
* FIX (codport): `_declare_world_models` also declares clip models that have collSurfs (so they
  convert); `add_world_static_models` places clip placements with no matching graphics placement in
  `collision_only_nodes` with the clip record's own transform; `build_collision` appends them to
  map_col only; finding `WORLD_PROP_COLLISION_ONLY`. Tests: `tests/test_collision_only_props.py` (2).
* mp_area51 unaffected: 0 source-only clip placements there, and all 234 solid models are already in
  its graphics model table. The installed v21 stands.
* **Staged mp_nuked v21** (`Documents\codport\mp_nuked_bo2_v21`, packaged exe rebuilt with 622 tests):
  convert exit 0, no FATAL/ERROR; `WORLD_LIGHTMAP_CONVERTED` 1024x3072; 1,384 props + 1
  collision-only; 27 techsets. 10,552,768 B, sha256 `b8a991fe…a121`. Audit ok, 0 blocking, 0 warnings:
  lightmap 1024x3072 (three pages); static models 1,385 shaped like stock; world brushes 5,689 =
  5,689; triangles 87,259 = 87,259; prop placements 1,323 = 1,323, tris 79,767 = 79,767; spawns in
  solid 2 = source 2; hulls 4 = 4; routes 344/114 with 0 port-only either way; floors 316/316.
  NOT installed (never installed before; staged for the user).

## 3p. IN-GAME RESULT (user, 2026-09-15): v21 mp_area51 and staged mp_nuked abort at load

* `console.log` (mp_nuked session): after `*** Client : mp_nuked running...`
  `COM_ERROR (0): Vertex type 1 doesn't have the information used by shader
  pimp_shader_lprobe_55ebacd1.hlsl in material mc/mtl_p_us_street_light_bulb_off`.
  User reports the same error on mp_area51 (that session's log was overwritten).
  The "Could not load material hud_*/veh_hud_*/compassping_*" lines before it are the usual
  non-fatal MP UI misses. This could not appear before v19: until then the map-local
  technique sets were dangling, so the material had no shader to check.
* Root cause: the matcher gave model materials `mlv_` technique sets. The bulb's Black Ops
  techset was a plain model one (`mc_l_sm_r0c0n0`); it got `mlv_lit_sm_r0c0n0_3qf192ew`
  although stock `mc_lit_sm_r0c0n0_2z223015` (common_mp) exists. mp_area51 had 16 materials
  on two `mlv_` sets, mp_nuked 2.
* Measured over 815 cached stock techset JSONs (vertexDecl routing): `mc_` 207 sets route only
  sources 1–4 (+0 position), never 5; `mlv_` 66 of 74 route source 5; `wpc_` 44 of 75 route 5
  (world lightmap UVs). Stock uses `mlv/` materials only on dedicated vertex-lit `mlv/` models.
  So a material on model or effect geometry must never get `mlv_`/`wpc_`.
* The offline audit did not catch it: it checked embedded techsets were byte-identical to
  donors, not that each suits the geometry drawing it.
* FIX: `techsets.NON_WORLD_FORBIDDEN_FAMILIES = {mlv, wpc}`; `MaterialConverter._choose_techset`
  rejects them for non-world materials at every step (stock match, passthrough, ranking);
  `MaterialBinaryValidator._check_draw_families` makes it FATAL `MAT_WRONG_DRAW_FAMILY`; the
  output audit dumps the fastfile's materials and blocks any non-`wc/` material whose techset
  routes a vertex source beyond 0–4 (`check_material_vertex_needs`). Tests:
  `tests/test_model_draw_family.py` (4), audit test (1); 105 related tests pass.
* Replay of the new audit check on the two v21 builds that failed in game (their own
  materials + techsets, stock caches for references, 0 unverified): mp_area51 **17** blocking
  (the 16 `mlv_` materials + `mc/mtl_t5_veh_sr_decal_lo` on `wpc_lit_sm_b0c0_6j30z67q`),
  mp_nuked **4** (`mc/mtl_p_us_street_light_bulb_off` — the exact in-game error —
  `mc/mtl_flag_american` on `mlv_`, and `mc/mtl_veh_military_police_decals`,
  `mc/rus_dec_vista_mountains02_desert` on `wpc_`). The check would have stopped both installs.
  Packaged exe rebuilt with 627 tests before converting v22.
* User's second in-game error (v21 mp_area51): `Vertex type 1 doesn't have the information used by
  shader pimp_shader_lmap_3418199d.hlsl in material mc/mtl_t5_veh_sr_decal_lo` — the `wpc_` case
  the replay had flagged.
* **v19 is not a working rollback**: its zone embeds `mlv_lit_sm_b0c0s0_41731e52`,
  `mlv_lit_sm_r0c0_j60qqj0e` and `wpc_lit_sm_b0c0_6j30z67q` (zone lines 62, 63, 69) on model
  materials, so it aborts the same way. The earlier rollback advice was wrong; checklist corrected.
* v22 mp_area51 (exe with `{mlv, wpc}` forbidden): convert ok, **audit blocked 4** —
  `mc/mtl_data_recorder01_spin*` fell back to `lit_sm_r0c0n0_b1c1n1v1` (routes 5, 6, 8). Measurement
  had already shown all 269 `lit_` and 5 `wc_` sets route source 5. FIX: forbidden set is now
  `{mlv, wpc, lit, wc}`; test added. Dry run of the fixed choice with the real BO2 database over all
  materials: mp_area51 0 of 2,527 and mp_nuked 0 of 1,961 non-world materials on a set needing
  sources beyond 0–4; 0 left without a set; 12 unverifiable (HUD sw4 / motion-blur trivial sets).
* v22 mp_nuked conversion failed: `OSError: [WinError 112] There is not enough space on the disk`
  (C: 0.74 GB free). The user chose to move superseded builds to `D:\codport-archive`
  (projects\mp_area51_v2–v20 except v19, _bo2/_props/_fx/_fxport; Documents\codport\mp_area51_*,
  zm_coast2–5/test): robocopy, verify file count + bytes, then remove the C: copy.

## 3q. IN GAME (v22 mp_area51, user screenshot): world surfaces not drawn; props dark

* User: "the floor is missing the ground is missing and most of the buildings". Props, pipes,
  hangar frames draw and float in a white void; props and viewmodel very dark.
* ROOT CAUSE (measured on the shipped v22 dump): cell 0's AABB tree has 511 nodes, **all 134 world
  surfaces on the root only** (root childCount 2, surfaceCount 134); 0 of 256 leaves hold surfaces.
  Stock mp_nuketown_2020 cell 0: 814 nodes, root surfaceCount 3,166 == sum of leaf surfaceCounts,
  275 nodes carry surface ranges. The root spans the map, is never wholly in the frustum, so the
  engine descends into children that hold only models: the world is never submitted. Introduced by
  codport's `GfxWorldLinker::buildCellAabbTree` (prop culling, 2026-09-14), whose comment says
  "surfaces all stay on the root"; masked until now because the world was black (missing techsets).
* Also measured vs stock (same 54-byte coeff format): light grid DC stock ≈ 38.8k–40.6k mean
  (≈ +6k–8k over the 32,768 zero), port ≈ 33.0k–33.3k (+250–500), directional bands all zero →
  model/viewmodel lighting ≈ 15–30× too dim.
* sunParse, 4 stock maps (nuketown, raid, hijacked, dockside): ambientColor 0 and skyColor 0 in all;
  sunCd.w 12–14; exposure 3.0–3.36; fog opacity 0.8–1.0. Port copies BO1: ambient 0.2, sky ~2.0–2.5,
  sunCd.w 1, exposure 1, no fog. World lmap shaders mark `skyColorMultiplier`/`skyTransition` unused,
  `hdrControl0` used.
* Lightmap IWI byte order verified correct (format 1 RGBA; bytes R,G,B,A).
* Stock tree invariants (mp_nuketown_2020, 25 cells, 539 internal nodes): surfaceCount == children's
  sum in 539/539, children tile the parent's surface range in 539/539, smodelIndexCount == children's
  sum in 539/539. 409 leaves carry surfaces.
* Stock lightmap pixels (Unlinker read them from the IPAK; `D:\codport-analysis\nuke_images`):
  `_lightmap0_secondary` 512x3072 RGBA — page0 ambient decoded mean 1.03 / median 0.83, page1
  directional mean 2.16 / median 2.06, page2 alpha mean 0.36. Port atlas: page0 1.42 / 0.92, page1 0,
  page2 alpha 0.10. Same order of magnitude — the lightmap is not what turns the view white; the white
  is sky/void where world surfaces are not drawn.
* FIX (OAT fork `GfxWorldLinker::buildCellAabbTree`): root -> [leaf with every surface, model
  subtree]; every node's surface count and model list cover its subtree (model spans assigned after
  partitioning). Audit: `check_cell_aabb_trees` blocks when a static surface is in no leaf or a node's
  counts differ from its children's sums; tests added.

## 3r. v23 — both maps audited clean with the tree + material fixes (not yet installed: game open)

* OAT rebuilt 08:58 (Linker `24C2803B…` contains the tree fix; installed to tools\oat-world, previous
  pair in `previous-build-20260915-pre-celltree`). Packaged exe rebuilt 09:00 (629 passed, 1 skipped —
  the real-data brush test whose project folder is now archived on D:).
* mp_area51 v23 (`projects\mp_area51_v23`): 13,699,264 B, sha256 `43f4926de62075c9…3dd3d3`. Audit ok,
  0 blocking, 0 warnings: cell trees 513 nodes, 134/134 surfaces in leaves, 0 problems; material vertex
  needs 435 checked, 0 blocking, 0 unverified; techsets/refs/entities/light grid ok; props 4,744 stock-
  shaped; spawns in solid 0/256, routes 0 port-only either way, floors 564 within 4 units.
* mp_nuked v23 (`Documents\codport\mp_nuked_bo2_v23`): 10,334,080 B, sha256 `8f1828ecd1282268…c17eef84`.
  Audit ok, 0 blocking, 0 warnings: cell trees 104/104 surfaces in leaves; material vertex needs 259
  checked, 0 blocking; lightmap 1024x3072; props 1,385; spawns in solid 2 = source 2 of 277; routes 0
  port-only; floors 316/316.
* Plutonium was running at 09:11 (restarted by the user), so neither build was installed. Still known
  from measurement and not fixed: light grid 15–30x dimmer than stock (dark props/viewmodel); sunParse
  ambient/sky non-zero, sunCd.w 1 vs 12–14, exposure 1 vs 3, no fog.

## 3s. IN GAME (v23, user): "way better" but no ground, outer walls missing, poor blending

* Both v23 maps load (console: only the usual non-fatal HUD/menu misses).
* ~~Ruled out offline: winding~~ **WRONG — see §3t.** 154,609/154,609 port triangles agree with
  their normals, and that is the *inverted* state: every stock world measures 0.0000. Surface
  bounds (0 surfaces exceed them) stand. Render state of the ground (#61 `wc/glo_dirt_cracked_mud`):
  opaque, no alpha test.
* SKY: port world surface #86 `wc/sky_night` (techset `mc_skycubemaphdr_1f117w7u`, region
  emissiveOpaque) — the largest surface by area — drawn in the lit opaque range with depth write.
  Source BO1: techset `wc_sky`, sortKey 5, GfxWorld `sky.startSurfs` [893–898]. Stock BO2: **0 of 4
  worlds** have a sky material among world surfaces; each has only `sky.boxModel`. mp_nuked has the
  same (`wc/sky_day`).
* DRAW RANGES: stock mp_nuketown_2020 (materials dumped to D:\codport-analysis\nuke_materials):
  lit <- litOpaque 5,354/5,354; litTrans <- litTrans 158/158; emissiveOpaque <- none (shadowcaster)
  38/38; emissiveTrans <- emissiveTrans 47/47. Fork `GfxWorldLinker::loadMapSurfaces` put every
  surface in lit ("set all surface types to lit opaque"). Port v23: 54 (area51) / 23 (nuked) surfaces
  in the wrong range — decals, blends, alpha-tested, shadowcaster.
* FIXES: codport `WorldGeometryBuilder` skips `sky.startSurfs` and every surface sharing their
  material (`WORLD_SKY_SURFACES_EXCLUDED`) **— misindexed, removed walls instead; replaced in §3t**; OAT `loadMapSurfaces` stably reorders static surfaces by
  material cameraRegion into the four ranges; audit `check_surface_draw_ranges` blocks range
  mismatches and sky surfaces when a skybox model exists (stock nuketown passes: 5,090 checked, 0
  mismatched, 0 sky; v23 area51/nuked fail). Tests: `test_world_sky_surfaces.py` (2), audit (2).
* Open: our alpha-tested (`t0`) world materials are region litTrans / sortKey 4; stock's are
  litOpaque / sortKey 9. Light grid 15–30x too dim. Layered world materials still collapse to base.

## 3t. v24 blocked by the audit; two converter mistakes found (sky misindex, inverted winding)

* v24 (area51 sha `28ed7d21…`, nuked `fc34ff83…`; draw ranges 0 mismatched, trees ok) blocked only on
  `wc/sky_night` / `wc/sky_day` still being world surfaces. Cause: GfxWorld `sky.startSurfs` are **not
  indexes into the dumped `dpvs.surfaces` array**. area51 893–898 there are `wc/a51_hangar_corr_metal_02`
  and `wc/a51_metal_yellow_01`; the six `wc_sky` surfaces are 5452–5457 (nuked: 372–377 vinyl siding vs
  3171–3176). v24 removed 141 wall surfaces (3,820 triangles) and kept the sky. Never installed.
* Fix: sky surfaces found by source technique set `wc_sky*` (`is_world_sky_techset`, source techsets
  passed from `native_world`); `startSurfs` is only a count cross-check (`WORLD_SKY_SURFACES_MISMATCH`).
  Replayed on both v24 source packages: 6 surfaces / 12 triangles each, declared 6, no other material
  lost a triangle.
* **Correction to §3s (sky):** the sky is a six-plane box on the world bounds (area51 x −41,728..40,704,
  y −50,944..62,720, z −3,584..8,192), 12 triangles. It cannot hide the ground from inside; the §3s
  attribution was wrong.
* **Correction to §3s (winding):** area-weighted share of cross(b−a, c−a) agreeing with vertex normals:
  - Black Ops: area51 and nuked source 0.0000; array, golfcourse, silo, zombie_coast/moon/theater
    0.0000–0.0001 (all surfaces decoded).
  - Stock Black Ops II: carrier, dockside, express, hijacked, meltdown, nuketown_2020, raid, zm_highrise,
    zm_transit 0.0000. Only surfaces that decode inside their own bounds count (base
    `vertexDataOffset0 / 36`; 8–15% of stock surfaces, 6,311 in total; the rest use a mapping not yet
    understood). Every decoded surface agrees.
  - Ports v5–v24 area51, v20–v24 nuked: 1.0000.
  - Collision floors (|n.z| > 0.7) facing +z in index order: stock Black Ops II 0.0001–0.057 (7 worlds),
    Black Ops 0.0003–0.25, ports 0.9997 / 1.0000.
  Cause: codport wrote source index order into glTF, and `BSPCreator::RhcToLhcIndices` swaps two corners
  (glTF counter-clockwise → engine clockwise; `RhcToLhcCoordinates` is a rotation, not a mirror). Every
  world and collision triangle arrived inside out, so back-face culling removed the ground seen from
  above and the walls seen from outside — the v23 report.
* Fix: `WorldGeometryBuilder.iter_groups` and `collision_mesh` emit (a, c, b). Audit
  `check_world_winding` blocks above 0.5 for graphics and for collision; a dump that does not decode
  inside its own bounds is reported unverified, not trusted. Tests: `test_world_winding.py` (3),
  `test_world_sky_surfaces.py` (5); suite 639 passed, 1 skipped.
* Unchanged: the explicit world-mesh import (`add_source_world`), which these conversions do not use;
  its winding is unverified.

## 3v. v25 — winding + sky fixes; mp_area51 audited clean (staged: game running)

* Packaged exe rebuilt with the §3t fixes (639 passed, 1 skipped). Linker unchanged from v24 (`8C8E28A5…`).
* mp_area51 v25 (`projects\mp_area51_v25`): 13,793,920 B, sha256 `d664e9629b198ccd…6b64`.
  Audit ok, 0 blocking, 0 warnings:
  - world winding: 0.00 counter-clockwise share on 133/133 decoded surfaces (v24 1.00);
  - collision floors: 0.0003 facing up (v24 0.9997);
  - draw ranges 0 mismatched, no sky surfaces (6 excluded, 12 triangles), trees ok;
  - vertex needs 0 of 435; spawns in solid 0/256; routes 445 pairs, 0 port-only either way;
    floors 564 within 4; props 4,744.
  - Installed at 10:27, not by this session (installed sha256 = audited; v23 kept as
    `.bak-20260915-102713`).
  - games_mp.log: the last session was mp_area51 — joined, ExitLevel at 10:30 match time (a normal
    end), log closed 10:44.
  - console_mp.log after the load shows only the usual non-fatal misses (configStrings csv, zm
    animscripts). No crash dumps since 10:00. Visual result not yet reported.
* mp_nuked v25 (`Documents\codport\mp_nuked_bo2_v25`): 10,393,600 B, sha256 `2ceeed4ed95da806…5d26`.
  Audit ok, 0 blocking, 0 warnings:
  - winding 0.00 on 103/103 decoded surfaces; collision floors 0.0000 facing up;
  - draw ranges 0 mismatched, no sky surfaces (6 excluded), trees ok;
  - vertex needs 0 of 259; spawns in solid 2 = source 2 of 277; routes 458 pairs, 0 port-only;
    floors 316 within 4; props 1,385; lightmap 1024x3072.
* mp_nuked v25 INSTALLED 12:17 by this session, with the game closed. Installer exit 0; installed
  sha256 = audited `2ceeed4e…`; v23 (`8F1828EC…`) kept as `mp_nuked.ff.bak-20260915-121753`; 720 .iwi.
* Both usermap folders now hold 3 backups. `Install-ToPlutonium.ps1` keeps 3 and permanently
  deletes older ones, so before the next install move the oldest backup out (to codport-backups,
  verified) rather than letting it prune.
* v26 (sort keys, §3u) waits: the codport GUI (dist\codport\codport.exe, PID 18268) is open, and
  the build must rebuild dist and replace tools\oat-world\Linker.exe.

## 3w. Lighting vs stock (measured afternoon 2026-09-15; fixes in source, not yet built into a map)

* **Stock** (nuketown_2020, raid, hijacked, dockside):
  - sun primary light white; sunCd rgb tint, w 12–14; exposure 3.0–3.36;
  - ambientColor 0, skyColor 0;
  - fog on in all: opacity 0.8–1.0, HDR colours 1.3–11.9, sun lobe opacity = fog opacity, inner 0°,
    outer 30–88°;
  - primary lights 6–22; reflection probes 25–29.
* **Port v25:**
  - sunCd.w 1, where BO1's own `sunlight` is 14 (nuked) / 18 (area51); sun light tinted;
  - ambient 0.08–0.25; skyColor 0.8–2.5, invented (BO1 GfxWorld skyColor is 0);
  - exposure 1 (BO1 value);
  - baked fog off: BO1 sets fog in createart `setVolFog`, and the compiled port script still
    contains the call;
  - 2 primary lights; 1 probe, `$black`.
* **Stock lightmap shader** `pimp_shader_lmap_353f0d80`: world normal = normalize(v3 + nx·v6 + ny·v5);
  page 2 is dotted with that normal, so **page 2 direction is world space** (BO1's is tangent
  space). Lit colour × `hdrControl0.x`, then sqrt.
* **Lightmap units:** stock nuketown page0 p75/p90 1.81/2.34, page1 3.78/4.40; BO1 mp_nuked decoded
  ambient 0.53/0.84, directional 1.46/2.22 — stock is 2–3× higher, and its exposure 3× higher.
  Whether exposure multiplies or divides is not known offline, so **exposure is left at the source
  value**.
* **Light grid:**
  - BO1 per-sample mean byte/255 luminance is 0.39–0.56, with median ~0.45 on both the night map
    (area51) and the day map (nuked); per-sample 56-slot spread ~0.6. That is not linear radiance
    (likely normalised or log-encoded).
  - Stock DC−32768 medians 2.9k–7.5k; |L1|/DC 1.2–1.5.
  - No 56-direction table in BlackOps.exe (G: install), scanned as float32/64/16 and int8/16:
    only the 162-normal table and two random-number tables.
  - The scale is left unchanged pending an in-game look.
* **Fixes, in source:**
  - `GfxWorldLinker::loadSunData`: sunCd.w = worldspawn `sunlight`; skyColor 0 unless `_skycolor`;
    sun fog lobe from worldspawn keys.
  - `ComWorldLinker`: sun primary light white.
  - `codport/convert/fog.py` reads `setVolFog` into worldspawn fog keys (`test_volfog.py`, 4 tests).
  - `linker.py` strips ANSI from linker output.
  - OAT rebuilt 14:00, not installed (codport GUI open). Suite 649 passed, 1 skipped.

## 3x. Zombies: why zombie_coast cannot load (measured)

* **In game** (console_zm.log 12:03, the 09-13 build): the map fastfile loads, then
  `COM_ERROR (1) Could not load default asset 'defaultweapon_mp' … Tried to load asset 'death_self_zm'`.
* **Weapons:** codport references `ZOMBIES_WEAPONS` (defaultweapon_mp, zombie_fists_zm,
  death_throe_zm, death_self_zm, m1911_zm, frag_grenade_zm, knife_zm) from the runtime zones.
  - Zone index: all seven exist **only** in stock zombies map zones (zm_buried / highrise / nuked /
    prison / tomb / transit / transit_dr; defaultweapon_mp also in patch_mp).
  - None is in any zone a custom zombies map loads (§3j). `pipeline.py`'s "resolves from
    common_zm/code_post_gfx_zm" is wrong.
* **Weapon dependencies:** dumped from stock zm_nuked.ff (103 weapons). Their view / world /
  projectile models, viewmodel animations (m1911_zm: 57 asset-like values), muzzle FX and HUD icons
  are also absent from the ZM runtime zones.
* **zombie_coast v25 reconversion** (`Documents\codport\zombie_coast_bo2_v25`): the link fails. Four
  FX materials bind images zombie_coast.ff does not carry (`fxt_env_snow_flake_cloud_01`,
  `fxt_env_water_drip_pcloud_03/04`, `fxt_env_water_plume_dense`); all four are in BO1
  `main\iw_04.iwd`. `map_shell` already reads BO1 iwds for shell assets; the material repair rules
  do not.
* **Reference maps:** the older `zm_factory` / `zm_cosmodrome` usermaps cannot be opened by OAT
  (block offset error), so they cannot show how a working custom map carries its weapons.

## 3y. XAnimParts passthrough in the OAT fork (zombies weapons, step 1)

* The user chose full weapon support. OAT had no XAnim loader or dumper for any game: `ObjWriterT6`
  had `// REGISTER_DUMPER(AssetDumperXAnimParts, …)` and `ObjLoaderT6` had
  `// …AssetLoaderXAnim…`, both commented out.
* **Added:**
  - `src/ObjWriting/Game/T6/XAnim/XAnimDumperT6.{h,cpp}` and
    `src/ObjLoading/Game/T6/XAnim/LoaderXAnimT6.{h,cpp}` (`codport_xanim`).
  - File `xanim/<name>.cpxa`, magic "CPXA" v1. It mirrors every field and conditional array
    `Writer_XAnimParts` serialises: bone-name and notify script strings as text, the delta part's
    trans / quat2 / quat with their trailing inline index arrays (8-bit when numframes < 256), the
    six data arrays, and the index table.
  - Registered in both files. Premake regenerated; OAT rebuilt 14:22.
* **Verified:** stock zm_nuked.ff → 1,711 animations dumped (0 streamed, 28 with ≥ 256 frames).
  404 of them, including all 28 large ones, linked into a new fastfile and unlinked back
  **byte-identical, 404/404**; then **all 1,711 → 11,069,120-byte fastfile → 1,711/1,711
  byte-identical**. That proves OAT carries them unchanged, not that the game plays them.
* **Linking the seven core weapons** from a stock zm_nuked dump (`--add-asset-search-path`), with
  exactly the 11 ZM runtime zones loaded:
  - Dumped images as DDS: the chain for `defaultweapon_mp` failed on image
    `~~-gmtl_t6_wpn_grenade_frag_s~38c20045` even though its `.dds` was present. The Linker's T6
    image loader reads `.iwi` only, so the donor must be dumped with `--image-format IWI`.
  - With IWI images: defaultweapon_mp, zombie_fists_zm, death_throe_zm and death_self_zm
    resolved. m1911_zm failed on `t6_wpn_pistol_m1911_world` → physpreset `weapon`, which is in no
    runtime zone, so physics presets and constraints were added to the dump.
  - With physics presets added: **all seven link, 0 problems**. zmweap.ff 981,248 B holds 7 weapons,
    56 xanims, 14 xmodels, 41 materials, 102 images, 20 techsets, 18 fx, 2 tracers, 2 physpresets and
    1 camo. The techsets are embedded only because no loaded runtime zone contains them.
  - `codport/bo2/zombies_weapons.py` (+ `test_zombies_weapons.py`, 6 tests) builds and caches the
    donor (`%LOCALAPPDATA%\codport\donors\zm_nuked`, marker `codport_donor.json`). A donor is trusted
    only with weapons, IWI images and `.cpxa` animations; a stock Unlinker has no passthrough and
    would leave the animations out. The existing dump was verified and marked ready.
  - **Wired:** `Pipeline._declare_zombies_defaults` builds the seven weapons when the donor is ready
    and records it in `scratch["weapon_donor"]`. Otherwise they stay referenced and
    `ZM_WEAPONS_NOT_BUILT` (ERROR) is reported. `build()` passes the donor as
    `--add-asset-search-path` (`Bo2Linker.link(asset_search_paths=…)`). `test_zombies_zone.py`
    was rewritten: its old "referenced, not built" assertion was the bug.
  - New repair rule `RecoverTextureFromSourceArchives` (before `ReferenceUnresolvedTexture`) rebuilds
    a material's missing image from the source game's `main/*.iwd`, reusing map_shell's recovery
    (`source_archives`, `recover_source_image`). It targets zombie_coast's four FX images.
  - Suite 654 passed, 1 skipped. Not yet run end to end: a zombies conversion needs the fork Linker
    and Unlinker installed and dist rebuilt, both blocked while the codport GUI is open.

## 3z. v26 run (user closed the codport GUI and Plutonium, ~14:48)

* Chain `v26_chain.ps1`:
  1. install the fork Linker/Unlinker (sort keys, lighting, xanim passthrough) with a verified backup;
  2. Build.ps1;
  3. convert and audit mp_area51_v26, mp_nuked_bo2_v26 and zombie_coast_bo2_v26.
* Before installing, each usermap's oldest backup was moved (copy → sha256 verify → remove) to
  `codport-backups\plutonium-before-v26-20260915-145025`: mp_area51 `.bak-20260915-091449`, mp_nuked
  `.bak-20260915-081618`, zombie_coast `.bak-preweapon`. Two are left beside each map, so
  Install-ToPlutonium's keep-3 prune deletes nothing.
* **Results:** tools installed (Linker `F55EDD1B…`, Unlinker `52AD20A1…`; previous `8C8E28A5…` /
  `48B2AA44…` in `previous-build-*-pre-v26`); Build.ps1 ok, 659 passed.
  - mp_area51 v26: 13,891,776 B, sha256 `87018db0…71ca`. Audit ok, 0 blocking.
    - Shipped sunCd (0.996, 0.957, 0.839, **18**); ambient 0; sky 0; exposure 1.
    - Fog colour (3.96, 4.20, 6.12), opacity 0.624, base 406, half 3201.8; sun fog (6.12, 5.64, 3.72),
      inner/outer 1.57/50.37°, pitch/yaw −39.5/267.6. Sun primary light white.
    - Sort descending steps 0; winding 0.00 / 0.0003; spawns 0/256; routes 0 port-only.
  - mp_nuked v26: 10,388,224 B, sha256 `2dbf88d9…213a`. Audit ok.
    - sunCd.w **14**; ambient/sky 0; fog (4.41, 3.34, 2.70), opacity 1.0, base 874.8, half 2740.
    - Sort steps 0; spawns 2 = source 2.
  - **Both installed 15:10** with the game closed: installed sha256 = audited; v25 kept as
    `.bak-20260915-151013` / `.bak-20260915-151017`; 3 backups each, nothing pruned.
  - zombie_coast v26: **no fastfile**.
    - The seven weapons were declared as built with the donor passed (no weapon errors).
    - `RecoverTextureFromSourceArchives` recovered each missing image, but `DropMissingZoneAsset`
      dropped the same material over the same link failure. The Linker surfaces one missing image per
      pass, and the budget of 4 ran out.
    - Offline scan: **57** bound images neither built nor referenced, **57/57** in BO1
      iw_01/iw_04.iwd.
  - **Fix:** `codport/convert/texture_closure.py` recovers every missing material image in one sweep
    at the start of `repair_loop` (`test_texture_closure.py`, 3 tests). `DropMissingZoneAsset` now
    skips a material whose texture was recovered in the same pass (+1 test). Suite 663 passed,
    1 skipped. Rebuilding as zombie_coast_bo2_v27.

## 3aa. v26 in game (user), the v25 crash dump, and the v27 / v28 fixes (evening 2026-09-15)

* **User report.**
  - v26 mp_nuked and mp_area51 "completely crashed" at load. The console reached `client 'aidenwrld'
    connected` and the usual `Could not load material` lines, then stopped. No dump was written.
  - About v25 mp_nuked:
    - no walking animation, "like you were gliding";
    - very bright and shiny;
    - crashes after walking far, "probably too close to too many objects";
    - bullets pass through certain things;
    - S&D bombs and care packages stand on area51 and nuked in every mode.
* **v25 crash dump (15:06, mp_nuked), render thread. Not resolved offline.**
  - Call chain: `0x74a720 → 0x74a4d0 → 0x749ED0 → 0x751C20 → 0x751A00 → 0x77E190 → memcpy`.
    - `0x749ED0` walks a command list: word size at +0, active byte at +2.
    - `0x751C20` sets viewport and scissor, then flushes the pending vertices (count in
      `[0x3a2282c]`, 32 bytes each).
    - `0x751A00` draws each pass of the current technique: `[state+0x1158]` is the MaterialTechnique
      (`passCount` at +6); `[state+0x115c]` is the MaterialPass (arg counts at +0xc, +0xd, +0xe).
  - `0x751A00` compares `used + count*32` with the dynamic buffer's capacity. When over, it calls
    `0x909DA0(0x25)`, which is a bare `ret` in this build.
    - It then maps the buffer (NO_OVERWRITE when `used ≠ 0`) and copies at `pData + used`.
    - The copy ran off the mapped region: a write to `0x79610000` after `0x800` of a 192-vertex
      (`0x1800`-byte) batch.
    - So the buffer was already full for that frame. What filled it cannot be read: the minidump
      holds neither the image's data sections nor the mapped buffer.
  - The user's Dex scripts (`storage\t6\scripts`, untouched) do no debug drawing: no
    print3d/line/box, only hud elems with settext. Kept for comparison with a future dump.
* **Collision had no surface types.** This is the shoot-through defect and plausibly the "gliding"
  (no footsteps). Not confirmed in game.
  - mp_nuked v26 clipmap: 2 materials (`mc/mtl_p_glo_flower_pot_dirt` and an empty name), flags 0,
    and every one of its 10,608 AABB nodes names material 0.
    - Source: 394 materials, 48 used by the soup.
    - Stock mp_nuketown_2020: 704 materials, 164 used.
  - Brush sides were already exact: 22,691, with flag histograms identical to the source.
  - Soup triangles map to materials through AABB leaves and then partitions. Coverage: mp_nuked
    7,492 / 7,492; mp_area51 22,016 / 22,052. No triangle is claimed by two materials.
  - Content bits are copied exactly, SOLID or not.
    - 5,595 of source mp_nuked's 7,492 soup triangles have no SOLID bit (carpet and sand are 0x2080).
    - So do 27,843 of stock mp_nuketown_2020's 37,480, astroturf and sidewalks included.
  - **Fix:**
    - `CollisionMesh` carries `triangle_materials` and `materials`, and splits with `material_chunks`;
      `WorldGeometryBuilder._collision_triangle_materials` fills them.
    - `build_collision` writes one glTF material per source clip material, with
      `extras.surfaceFlags` / `contentFlags`.
    - Fork: `JsonMaterialExtras` plus `BSPCreator::LoadMaterials` read those extras.
    - Linker `43701A49…` / Unlinker `B0953AE0…` installed 17:20. The previous pair is in
      `previous-build-20260915-172020-pre-collmat`.
    - Patch `codport-oat-fork-20260915-collmat.patch` (53 files) applies to a clean `e4fb8b47`.
    - 3 tests added in `test_world_geometry.py`.
* **Gametype objects in every mode.**
  - `add_static_models` baked every script_model into the world as a visual-only prop: no entity, no
    collision.
  - Absent from the shipped mp_nuked entities, by model (tag):
    - `mp_supplydrop_hq` ×5 and `t5_weapon_briefcase_bomb_world` ×5 (`hq`);
    - `p_glo_bomb_stack` ×4 (`bombzone` / `sab`);
    - `prop_suitcase_bomb` (`sd`);
    - `mp_flag_neutral` ×2 (`ctf`);
    - `p_glo_cardboardbox_4` ×7 (`twar dom hq sd dem`).
  - `_gameobjects::main` cannot delete a prop, and the sd/hq scripts cannot find one by targetname.
    Those props also had no collision: doors, barrels, vans, crates.
  - **Fix:** `_add_script_model` emits each script_model as an entity with its `model` and every
    source key. misc_models are still placed as props. A script_model whose model did not convert is
    dropped, with a note. Tests: `test_script_model_entities.py` (4).
* **zombie_coast v27.** The fastfile built (19,474,688 B, `5cc24c42…`) but was not installed. What
  blocked it, and the fix for each:
  - **Audit: technique sets differ.** 25 technique sets came from the zm_nuked donor and are byte-equal
    to it; only the project folder was consulted. Fix: `check_techsets(..., donor_roots)`, and
    audit_build passes the donor for zombies (+2 tests).
  - **Audit: 3 references resolve nowhere.**
    - The references: `misc/fx_equip_light_green`, `misc/fx_equip_light_red`,
      `weapon/muzzleflashes/fx_muz_ar_flash_1p_4_arc_mb`. They were substituted from multiplayer zones
      a zombies map never loads.
    - Fix: `refit_substitutions` and `_fit_fx_to_zombies_runtime`.
      - Runtime-zone stand-ins stay references.
      - Donor-only stand-ins are built from the dump.
      - The rest are re-matched against runtime ∪ donor (`test_fx_refit.py`, 4).
  - **Convert: `MAPENTS_NO_SPAWNS`.** The shipped entities hold 4 `initial_spawn_points` structs, which
    zombies spawns on. The validator now counts them (`test_mapents_spawns.py`, 3).
  - **Convert: `SHELL_ASSET_MISSING compass_map_zombie_coast`.** The BO1 script comments out
    setupMiniMap. The asset is required only when a script calls it (`test_shell_minimap.py`, 3).
  - **Open:** `SCR_MISSING_MATERIAL` for zom_hud_icon_fuse, bottle and vril. The images exist in BO1
    `iw_29.iwd` but are not recovered yet.
* **v27 chain results** (Build.ps1: 682 passed).
  - **mp_area51 v27:** 13,889,664 B, `d0b1db5a…4eb3`, audit ok.
    - Clip materials 115 (108 typed); 15,553 AABB nodes over 114 materials.
    - 194 script_model entities, 51 tagged. Spawns in solid 0/256; 0 port-only routes.
    - 17 script_models dropped:
      - 6 `t5_weapon_briefcase_bomb_world` (hq) and 9 `dest_rus_console_*`: models not converted and in
        no runtime zone;
      - 2 `mp_flag_neutral` (ctf): the model *is* in BO2's MP runtime zones, so it is now allowed
        (`runtime_contained`, +1 test). Rebuilding as mp_area51_v28.
  - **mp_nuked v27:** 10,397,504 B, `d43777e9…fea1`, audit ok. 50 clip materials (46 typed, 48 used).
    135 script_model entities, every gametype prop present.
  - **Both installed 17:44** with the game closed; installed hash = audited hash.
    - The oldest backup of each was moved, verified, to
      `codport-backups\plutonium-before-v27-20260915-174427`.
    - v26 is kept beside each map (`.bak-20260915-174428` / `-174431`).
  - **zombie_coast v28:** references ok and 95/95 script_models ship. Not installed; rebuilding as v29.
    - The techset audit still failed. The project's `zone_raw` holds a stock-MP copy of those 25
      technique sets, while the linker shipped zm_nuked's (shipped == donor, != raw). My v27 check had
      looked in `zone_source`, which was wrong. `check_techsets` now checks whichever candidate the
      fastfile matches (+2 tests).
    - The FX re-fit took a behavioural match (zapper light → `fx_zmb_nuke_nuclear_lightning_os`). It now
      accepts only exact or same-name matches (+1 test).
    - HUD icons are now recovered in the converter source (`_build_script_materials`, +2 tests).
* **Render dvars present** in this build (console dump), for a load-crash bisect: `r_fog`, `sm_enable`,
  `r_fullbright`, `cg_draw2D`, `hud_enable`, `fx_marks`, `r_lightTweakSunLight`, `r_exposureTweak`.
  `r_drawWorld`, `r_drawXModels`, `fx_enable` and `r_drawDecals` were not found in the dump. The
  checklist bisect uses only names that were found.
* **Caveat:** v27 carries every v26 change (lighting, fog, sort order, camera regions) behind v26's
  unexplained load crash, so v27 may crash at load the same way.
* **v29 chain** (Build.ps1: 688 passed).
  - **zombie_coast v29:** converted with no blocking findings. 19,496,320 B, `efe1d54c…764f`, audit ok.
    **Installed 17:59**, game closed, installed = audited; the previous build is kept as
    `.bak-20260915-175844`, with 3 backups and nothing pruned.
  - **mp_area51 v28** (CTF flags only) was stopped mid-conversion at the user's request ("rebuilding is
    taking way too long"). The fix is in source for the next area51 build.
  - Timing: packaged rebuild about 4 min; each conversion 3–5 min; each offline audit about 5 min,
    most of it the collision route oracle.

## 3ab. The silent crash, and all four maps rebuilt (evening 2026-09-15)

* **In game (user):** mp_kowloon v2 "instant error and crashed"; mp_nuked v27 rendered, then crashed
  "as soon as i load in", with a white, colourless world and solid black bushes.
  - No crash dump and no Windows error event. Plutonium's own log ends after `*** Client : running`,
    the demo file and `plutonium_mp.cfg` were both written, so the game exited through its own error
    path rather than faulting.
* **Cause, found by comparing dumps:** one material per map sits in a draw region whose technique its
  set does not have.
  - mp_area51 `wc/a51_dec_glass_broken`, mp_nuked `wc/mtl_t5_veh_movingtruck_decal_additive`,
    mp_kowloon `wc/kow_art_graffiti` — all on `wpc_unlitdecalblend_add_j26wq580`.
  - No stock material uses that set, so `_render_state_for` fell back to a synthesised pair marking
    only the unlit technique (slot 2); `_camera_region_for` put it in emissiveTrans, which the world
    draws with the emissive technique (slot 3).
  - v25 put the same decals in litOpaque, equally without their technique, and the map loaded: the
    emissive range is what the engine does not survive.
  - **Fix:** `MaterialConverter._family_render_state` borrows the pair from the nearest stock set of
    the same family (every stock unlit decal set marks slots 2 and 3; verified against the real
    database). `codport/validate/material_regions.py` blocks any build with such a material
    (`test_material_regions.py`, `test_material_family_state.py`).
* **White-out:** the v26 fog. Black Ops' colours scale to 3–6 at full opacity, which blends the whole
  map toward white. Fog is no longer baked (`native_world`), as in v25. `convert/fog.py` stays for a
  later calibration against a stock map.
* **Black foliage:** v26 zeroed `ambientColor` to match stock maps, whose light grids light models
  properly; a port's does not. The fork now carries worldspawn's `_ambientcolor` again (nuked 0.08,
  area51 0.20, kowloon 0.40, coast 0.16). skyColor stays 0 — that was what washed v25 out.
* **mp_kowloon would not build:** `anim_int_interrogation_chair_ui` has two root bones
  (`..._lod0` and a detached `tag_origin` → `origin_animate_jnt`), and OAT's loader demands one
  (`Skins must have exactly one common root node`, `GltfLoader.cpp:443`). The drop rule then removed a
  model the world still placed, so the link could not recover.
  - **Fix:** `codport/formats/glb.py::join_skin_roots` re-parents extra roots under the first, keeping
    every joint's world transform (`test_glb_skin_roots.py`). Verified by linking the fixed chair alone.
* **zombie_coast script errors, in the order the game found them:**
  - v29 `give_ballistic_knife`: the three stock scripts every zombies map carries were missing. Now
    built from the donor dump.
  - v30 `_zm_melee_weapon::add_stub`: the base `zm_nuked.ff` copy lacks it. The donor now dumps
    `zm_nuked_patch.ff` over the base (DONOR_VERSION 3).
  - v31 `check_point_in_active_zone`: Black Ops' name; Black Ops II has
    `_zm_utility::check_point_in_enabled_zone`. Added to the API table as a rename.
* **Script link check (`codport/validate/script_link.py`), and its limit:** unqualified names are
  judged leniently — any name a stock script calls and none defines is a builtin.
  - Requiring two callers flagged `hasdobj`, `precacherumble`, `useweaponhidetags`,
    `setplayercollision` and `clearalternateaimparams`, all real, on v32.
  - It would not have caught `check_point_in_active_zone` on merit either: stock
    `_zm_weap_cymbal_monkey` calls it and *is* reached when stock zm_nuked loads.
  - What separates them is the parameter count the engine reports ("with 1 parameters"), which
    gsc-tool's listing does not give. The API table carries that case.
* **Installed 19:2x, game closed, every installed hash equal to its audited build:**
  - mp_nuked v28 `96b09a00…`, mp_area51 v29 `b61107e6…`, mp_kowloon v3 `bd2d74fd…`,
    zombie_coast v32 `f14c714f…`.
  - zombie_coast reached 168 scripts with 0 problems beyond stock's 6; material regions clean on all
    four (324 / 486 / 459 / 400 materials checked).
  - Older backups were moved, hash-verified, into `codport-backups\plutonium-before-allmaps-*`.
* **Still open:** the walking-near-many-objects crash (v25 dump: dynamic vertex buffer overflow, cause
  of the excess vertices unknown); exposure and light-grid calibration; `mp_area51_v28`, a folder from
  a conversion the user stopped, left untouched.

## 3ac. zombie_coast: the startup hang is inside `_zm_blockers::init()` (2026-09-15, 22:30)

Work continued on the **patched map build** in the separate Codex workspace
(`Documents\Codex\2026-09-13\referenced-chatgpt-conversation-this-is-an-2\work\coast-fix\bo2`),
not on v32 from this repo. That workspace's earlier fixes (the `misc_freefall` vehicle crash, the
zipline client script, the rain-loop `realwait`, the startup order, HUD isolation) are all still in
place; nothing here rebuilds from an untouched map.

**Measured, from the 56-checkpoint diagnostic the user ran:** `console_zm.log` prints every
`CODPORT_STARTUP` 1-16 and every `CODPORT_ZM` 1-25, then 385 × `potential infinite loop in script`,
then the log stops mid-line (the user killed the game). Checkpoint 26 (`_zm_bot::init()`) never
prints, so `maps/mp/zombies/_zm_blockers::init()` never returns. No script error appears anywhere in
the log, so the script-link work from §3ab is holding.

A CoD script thread runs immediately until its first wait, so `init_blockers()`'s `array_thread`
calls are effectively synchronous: any spawned `blocker_init` / `door_init` / `debris_init` that
never yields stops `init()` from returning. The built zone (read back out of the fastfile, not from
`zone_raw`) has 32 `exterior_goal` structs — each targeting 7 brush models, one `clip` and six
`board` — 10 `zombie_door` triggers, 8 `zombie_debris` triggers, **0 `flag_blocker`**, **0 zbarrier
entities** and **0 pathnodes**. Black Ops 1 barriers are brush models; T6's are the animated zbarrier
entity, so `self.zbarrier` stays undefined through `blocker_init` and stock
`blocker_attack_spots()` reads `self.zbarrier getzbarriernumattackslots()` on undefined. Reading the
decompiled patch_zm `_zm_blockers` (plus `_zm_utility`, `_utility`) found no loop that can spin on
this data, so the next build measures rather than guesses. The missing pathnodes are a separate
open problem for zombie pathing.

**Installed (diagnostic, not a fix, not yet run in game):** `outputs\coast-blockers-diagnostic`.
`maps/mp/codport_coast_zm_blockers.gsc` is a map-side copy of `init`, `init_blockers`,
`blocker_init`, `door_init` and `debris_init` carrying `CODPORT_BLK` checkpoints and the index of
the entity being processed; `array_thread` is written out as an indexed loop. Everything else still
resolves to the stock script through the include. `codport_coast_zm_init.gsc` changes only its
statement-25 call. Linker exit 0; the fastfile was unpacked again and both scripts compared
byte-for-byte with the compiler output (19,533,376 bytes, sha256 `7c42823bdfd0…`); the replaced
build is kept as `zombie_coast.ff.bak-blk-diag-20260915-222855`.

## 3ad. zombie_coast: the hang is stock `blocker_attack_spots()` on a map with no zbarriers

The user ran the CODPORT_BLK build. It stops on the **first** barrier:

```
CODPORT_BLK 11 goal 0 / 30 blocker_init enter / 32 pf2_auto1 targets 7 / 33 target 0..6
CODPORT_BLK 36 targets done / 37 nodes 0 / 38 nodes done
CODPORT_BLK 40 no zbarrier on this goal
potential infinite loop in script ...
```

**Root cause.** Black Ops 1 barriers are boards and bars on a clip brush; T6's are one animated
`zbarrier` entity per barrier. Stock `_zm_blockers::blocker_attack_spots()` opens with
`numslots = self.zbarrier getzbarriernumattackslots(); numslots = int( max( numslots, 1 ) );` and
then loops `for ( i = 0; i < floor( numslots / 2 ); i++ )`. With `self.zbarrier` undefined that call
does **not** raise a script error — it returns a value that makes the loop count unreachable, and the
loop has no wait. Everywhere else `_zm_blockers` touches `self.zbarrier` it is guarded with
`isdefined` and falls back to the chunk path, so the legacy barrier is supported and this one
function is the only gap. Calling an entity builtin on `undefined` returning garbage rather than
erroring is worth remembering: it turns a missing entity into a hang, not a diagnosable failure.

**Fix (map-side, `outputs\coast-blockers-fix`).** `maps/mp/codport_coast_zm_blockers.gsc` defines
`blocker_attack_spots()`: with a zbarrier it defers to the stock function untouched, without one it
uses Black Ops 1's own geometry, read out of `common_zombie.ff`'s
`maps/_zombiemode_blockers::blocker_attack_spots` (three spots: the nearest chunk sets the forward
distance less 36, the other two sit ±28 units along the goal's right vector, each ground-traced from
+60z), with a guard for an empty chunk array and T6's water-ignoring trace. Nothing global is
disabled. Linker exit 0, 19,537,728 bytes.

BO1 scripts are plain text in T5 **rawfile** assets, so
`Unlinker --include-assets rawfile zone\common\common_zombie.ff` gives the original source directly.
That is the reference to reach for whenever stock T6 code assumes an asset a BO1 map has no
equivalent of.

**Also visible in that run, not yet addressed:** `Unable to find server function:
"gamemode_callback_setup" in "maps/mp/zombie_coast"`; `CODPORT_BLK 37 nodes 0` — the built zone has
no pathnodes at all, so zombies have nothing to path on; and the long `Could not load weapon` list.

**Still to fold into the converter:** this is a map-side script in the Codex workspace, so a rebuild
from source would lose it. It belongs in codport as a BO1→BO2 zombies compatibility script emitted
for every such port, with a test, once a game run confirms it.

## 3ae. zombie_coast: the client never ran its zombie loader (`EXE_CLIENT_FIELD_MISMATCH`)

The barrier fix held. The next run printed all 32 barriers, 10 doors, 8 debris,
`CODPORT_BLK 21 init_blockers done`, `CODPORT_ZM 26` through `56`, `CODPORT_STARTUP map main
returned`, and **zero** loop warnings. The client then connected and the server dropped it with
`Server Disconnected - EXE_CLIENT_FIELD_MISMATCH`.

The engine prints both tables to the console first, which is what identified it:

```
*****CLIENTFIELD SETS FOR [Client]*****   every set COUNT : 0
*****CLIENTFIELD SETS FOR [Server]*****   world 1, actor 5, allplayers 9, toplayer 10, ...
```

The client had registered nothing at all. `clientscripts/mp/zombie_coast.csc::main()` carried
`// codport: removed clientscripts\mp\_zombiemode::main()` — Black Ops' **client-side** zombie
loader, dropped as unavailable. Black Ops II renamed it to `clientscripts/mp/zombies/_zm::init()`,
which is where the client registers its half of every client field; stock `zm_nuked.csc` calls it
from `start_zombie_stuff()`. codport already had the server-side mapping
(`maps/_zombiemode::main` → `_load::main` + `_zm::init`) and was missing its client twin.

**Converter fix:** `codport/gsc/bootstrap.py` gains
`Bootstrap(source="clientscripts/_zombiemode::main", steps=(clientscripts/mp/zombies/_zm::init,))`,
verified against the script index like every other step (confirmed present:
`ScriptIndex.has_function("clientscripts/mp/zombies/_zm", "init")` is true). Test:
`tests/test_gsc.py::test_the_client_zombie_bootstrap_is_substituted_too`. 46 gsc tests pass.

The same edit was applied by hand to the prepared map, which is not regenerated from source
(`outputs\coast-client-bootstrap-fix`), with four `CODPORT_CSC` checkpoints so the next log says
whether the client script runs and gets through the loader. Round-tripped out of the fastfile and
installed: 19,538,560 bytes, sha256 `eac734644 4eda…`; previous build kept as
`zombie_coast.ff.bak-client-bootstrap-20260915-224959`.

**Worth remembering:** client fields are compared as a *set*, not in registration order — the
engine prints each set alphabetically — so the client and server scripts need the same fields, not
the same sequence of calls.

## 3af. zombie_coast plays: gamemode, the missing AI node graph, exposure (2026-09-15, 23:40)

The client-field fix worked — the map loads, the player spawns and can walk and fly the whole
island. What it did not have: rounds, zombies, a starting pistol, anything buyable, water, George
Romero, and cyan/green patches on glass and rock.

**Rounds (and with them the loadout and the buy triggers).** Two bugs, one after the other.

1. `gamemode_callback_setup` did not exist in the map script, so no gamemode was registered and
   `_zm_gametype::rungametypemain()` returned on its first line. Black Ops has no gamemode concept,
   so nothing in the source map mapped to it.
2. Registering it as stock `zm_nuked` does — under `"zstandard"` — was still wrong. **The key is
   the value of the `ui_gametype` dvar**, and this install runs `zclassic` (`g_gametype` and
   `ui_gametype` both measured as `zclassic`). The tell was the leaderboard name changing from
   `lb_zm_gm_zclassic__1player` to `lb_zm_gm_zclassic_coast_1player`: the *location* had taken and
   the *mode* had not. Now registered for `zclassic`, `zstandard`, and the dvar's value if neither.

**The AI node graph was missing entirely — cause found, attempted fix REVERTED (see §3ag).** The converted entity list
held 2,291 nodes (2,173 `node_pathnode`, 59 each `node_negotiation_begin`/`end`); the shipped
entity string held none, which is why every barrier printed `CODPORT_BLK 37 nodes 0`.
`native_world.WorldGltfBuilder.add_entities` listed `PATH_NODE` and `NAV_HINT` in `emitted_roles`,
its handled-elsewhere set, because the class *reads* nodes to reconstruct floors and fallback
spawns — but reading a node is not emitting it. Black Ops II builds its AI graph from the entity
string and stock `zm_nuked` ships `node_pathnode` there like any other entity. Fixed by removing
both roles from that set; test `tests/test_path_node_entities.py`. **726 passed, 1 skipped.**

The prepared map was patched the same way by hand (`work/coast_world_fix.py`), injecting the nodes
into `map_col.gltf` only — the linker merges both BSP glTFs, so putting them in both duplicates
them. Convention confirmed against an entity with a known built origin: COD `(x, y, z)` is glTF
`(x, z, -y)`, yaw `t` is the quaternion `(0, sin(t/2), 0, cos(t/2))`. Verified in the shipped
entity string: 2,173 + 59 + 59, origins exact, `animscript "zombie_mantle_over_40"` and angles
intact.

**Vision sets.** The client applies four by name (`zombie_coast_2`, `_powerOn`, `_lighthouse`,
`_rovingEye`) and only `zombie_coast.vision` shipped, so `VisionSetNaked` failed and the film pass
ran on stale state — §-see `codport/convert/vision.py` for why that reads as "the textures did not
load". All four now ship as copies of the substituted Black Ops II file. Generalising this in the
converter (ship a file for *every* vision name the scripts reference, not just the map-named one)
is still to do.

**Exposure — asked for, only half-answerable.** Worldspawn was carrying Black Ops' `exposure
"0.45"` verbatim. No stock Black Ops II map ships an exposure key at all: `zm_nuked`,
`mp_nuketown_2020` and `mp_carrier` worldspawns hold only `lightgridoffset`, `lutmaterial`,
`fogtime`, `fsi`, `wsi`, `skyboxmodel`, `newsun`, `lightingquality`. The two engines do not share
the scale. Set to 3 in the prepared map, **but nothing in the OAT fork reads that key**, so it is
very likely inert — the user's measurement came from `r_exposureTweak 1` + `r_exposureValue 3`,
which are session-global dvars `SESSION_GLOBAL_RENDERER_DVARS` deliberately strips because they
leak into every later map. The real fix is the light/exposure bake (§4), still open.

**Open after this round:** water rendering, the cyan and green material patches, George Romero,
and whether zombies now spawn and path.

## 3ag. Path node entities alone crash the map; the weapon arsenal (2026-09-16, 00:30)

**The AI node fix in §3af was wrong and is reverted.** Shipping all 2,291 node entities made
zombie_coast crash during world load, before the map script's `main()`:

```
EXCEPTION_ACCESS_VIOLATION reading 0xc3b74ca9 at 0x005ffd13
  0x5ffced  movzx eax, word ptr [edi + 0x3c]    ; u16 link count
  0x5ffd10  mov   esi, dword ptr [edi + 0x40]   ; 16-byte-per-link array
  0x5ffd13  movzx eax, word ptr [esi + ebx + 4] ; <== link target index
```

— the path-node link walker, `edi` garbage, then a 144-byte node record whose origin is at
`+0x18`. Crash text: `last gsc pos 0x0 <FROZEN THREAD>`; the console stops before
`CODPORT_STARTUP entered map main`. Black Ops II's own maps carry **compiled path data**
beside their node entities and the world backend emits none, so the nodes arrive with nothing
linking them. Entities alone trade "no zombies" for "will not load". `PATH_NODE` and
`NAV_HINT` are back in `emitted_roles`, with the disassembly recorded in the docstring, and
`tests/test_path_node_entities.py` is deleted. **Writing the path graph in the OAT fork is the
real remaining blocker for zombies.**

**Weapons, measured.** 135 distinct `Could not load weapon` names on zombie_coast:

* 134 exist somewhere in Black Ops II; only `m16_upgraded_zm` does not.
* The zones a custom zombies map loads contain **one** weapon between them.
* Each stock zombies map's own zone carries 86-129 (zm_nuked 98, zm_transit 107,
  zm_highrise 108, zm_buried 109, zm_tomb 129, zm_prison 86). Building an arsenal is normal.
* In donor preference order the 134 resolve as zm_nuked 68, zm_prison 18, zm_highrise 6,
  zm_buried 7, zm_transit 3, zm_tomb 32.
* **Call of the Dead's own 52 weapons are a separate problem: 51 of them exist in no Black
  Ops II zone at all** (CZ75, Spectre, China Lake, crossbow, V-R11 `humangun`, Scavenger
  `sniper_explosive`, ballistic sickle, Matryoshka dolls, minigun, tesla gun). Those need a
  real Black Ops -> Black Ops II weapon conversion — definition, view and world models,
  viewmodel animations, sounds, FX — which codport does not have.

**Converter changes (727 passed, 1 skipped):** `Pipeline._zombies_arsenal` declares the donor
zone's whole weapon list instead of the seven-weapon core set;
`zombies_weapons.DONOR_ZONE_ORDER`, `resolve_weapon_zones`, `ensure_weapon_donors` and
`WeaponDonorSet` allow weapons to come from up to six stock zones, dumping only the ones a map
needs; `tests/test_zombies_arsenal.py`.

**Not every donor weapon links, and the reason is missing dependency data, not the weapon.**
`hk416_upgraded_zm` failed on `hud_mp_firerate_auto`: the zone index lists that image as
contained in zm_nuked.ff, but it is not among the 1,419 images the dump produced.
`work/coast_arsenal.py` links, reads the failing name out of the linker's own error, drops it
and links again, recording what it dropped.

* **`--search-path` does not fix it.** Tried, on the game's `zone/all` and `zone/english`:
  identical 1,419 images, and the Unlinker reported `Could not find data for image`. The
  change was reverted rather than kept on a hypothesis.
* **The data is in another fastfile.** `common_mp.ff` dumps 1,522 images including all eight
  `hud_mp_firerate_*`. `_fill_donor_images` now dumps `common_mp` and `common_zm` for images
  alone and copies in only the ones the donor lacks, so the donor zone's own copy always wins
  (`DONOR_IMAGE_FILL_ZONES`, DONOR_VERSION 6, test in `tests/test_zombies_arsenal.py`).
  Measured: 1,123 images filled, and the HK416 and LSAT link where they did not before.

**zombie_coast now builds 88 of the donor's 98 weapons** (30,173,504 bytes, sha256
`705e63ca8ff3…`). Ten are still dropped: `ray_gun_zm`, `ray_gun_upgraded_zm`,
`zombie_builder_zm`, `zombie_bowie_flourish`, `zombie_knuckle_crack`, `zombie_tazer_flourish`
and the four `zombie_perk_bottle_*`. The Ray Gun's cause is known -- `t6_wpn_zmb_raygun_world`
is not in the zm_nuked dump, though `..._view` is. The perk bottles have both models present,
so theirs is something else and is not yet measured.

**Next for weapons:** the fix is the multi-zone donor that is already written and not yet
wired in -- dump zm_transit as a second donor and pass both as `--add-asset-search-path`, so a
dependency missing from one stock zone is found in another. That is what
`ensure_weapon_donors` exists for; `Pipeline` still calls the single-zone
`ensure_weapon_donor`.

## 3ah. Recurring client crash, a gameplay diagnostic, textures and the ocean (2026-09-17)

User: still no zombies, no guns, texture issues.

**Recurring crash, twice at the same address** (2026-09-15 23:39, 2026-09-16 23:42):
`0x577734 movzx eax, byte ptr [eax + 9]` with `eax = 0`, called from a routine at `0x724cc0` that
walks a model's surfaces; last gsc error `CScr_PlayFX: invalid entity for local client 0, either
not in the snapshot for the client or dobj does not exist yet`. The client scripts make two
entity-attached `PlayFXOnTag` calls from start-up: the flares (static `coast_flare` script_models)
and `start_player_rain`, every 0.3s against the local player from the moment the client starts.
Both are now origin-based `PlayFX`. **This removes the evidence-backed candidates; it is not proof
either was the call** — the next crash dump, if any, says.

**Gameplay diagnostic.** `codport_gameplay_watch` in the map script prints `CODPORT_PLAY` lines
when the round-start flags, round number, zombie count, spawners, zones, or player weapons change.
Spawn points were checked first and are fine: 4 `initial_spawn_points` at the beach.

**Textures — converter fixes, 736 passed, 1 skipped** (`tests/test_material_texture_choice.py`):

* `MaterialConverter._bindings_best_first`. The Black Ops reader labelled 7 of 9 images on
  `mc_sw4_3d_dual_auto_blend` materials "colour"; the first-per-slot rule then gave 19 props the
  snow overlay's **gloss** map `snow_cliff_4_g` as colour — the green speckle. Bindings are now
  ranked: filename not contradicting the label, filename confirming it, image belonging to the
  material itself. Nothing is relabelled or dropped.
* `MaterialConverter._is_primary_slot` in `_conform_to_slots`. A shader slot named differently
  from the source binding (`Layer1Map`, `Diffuse_Map`, `Normal_Map`) was filled with `$white`, so
  the **glass** and **every zombie head and body** were untextured. Such a slot now takes the source
  texture of its semantic — but only a *primary* diffuse/normal/specular slot. The first version
  matched any `colorMap`-typed slot and put lamp colour maps into `mc_sw4_3d_vcs`'s `Vignette`,
  `LineMap`, `MaskMap`, `LookupMap`; that was caught in review of the patch output, all 57 touched
  materials were restored from backup, and the rule narrowed. An unknown slot's semantic is never
  trusted (`semantic_for` defaults to `colorMap`).

Applied to the prepared map with the converter's own functions (`work/coast_texture_fix.py`):
60 bindings in 42 materials, listed in `outputs/coast-texture-fix/changes.applied.txt`. Several
props got `snow_cliff_4_alpha_c` rather than their own `_c`, because their own colour maps were
never shipped — better than a gloss map, still not right. The iceberg family still uses
`tools_z8z5e5q6` (camera region `none`).

**Ocean.** `wc/zom_ocean_water_dynamic` had been matched to
`compositefx_watersheeting_color_distort_blur` — the camera-lens water-droplet post effect, region
`none` — because it is the only "water" technique set in codport's Black Ops II database, which has
**no world-water shader**. Now `wc_lit_sm_b0c0n0s0_w16w6e35` (lit, translucent, 19 stock world
materials, contained in `common_zm`) with `ocean_waves_bump` and the source's sky face, render state
taken from the database. A visible sea surface; no reflection, refraction or animation. The matcher
itself still needs a rule against picking composite screen effects for world surfaces.

Shipped-material camera-region audit: **626 checked, 0 problems**. Installed: 30,186,944 bytes,
sha256 `eda2ed2d91f3…`, backup `.bak-play-diag-20260917-002901`.

## 3ai. The cyan windows, and why the log goes quiet (2026-09-17, 00:45)

User screenshot after §3ah: the sky now renders (stormy clouds, previously black); windows still
cyan; green glints still on the ice at the lighthouse base; the sea a flat tan plane. No new crash
dump, so the §3ah crash change held for that session.

**The log stops at client connect in a normal session.** Plutonium writes `console_zm.log` out
only on an error or a clean exit; closing the game otherwise loses everything after the player
joins — including every `CODPORT_PLAY` line but the first snapshot. The watch now also puts a
compact summary in the kill feed via `iprintln` whenever it changes
(`CP r<round> zrl:<s|c|u> bs: spn: spw<n> zn<n> az<n> tot<n> zmb<n> wpn<n> <sessionstate>`).
The first snapshot, at map start, already reads `zombie_spawners = 0`, `zones = 0`.

**Cyan: exact shader family missed — converter fix, 740 passed, 1 skipped.** 31 of zombie_coast's
materials have a source shader whose name Black Ops II ships verbatim; behaviour scoring matched 19
and missed 12. Eight glowing lights (`mc_unlit_replace`, which BO2 ships as
`mc_unlit_replace_3j970129` in `common_zm`) got `mc_sw4_3d_vcs`, a screen-display shader whose
Vignette/LineMap/MaskMap/LookupMap inputs were all `$white`. `TechsetMatcher._exact_family` now
uses the source's own shader when Black Ops II has **exactly one** variant of it, within the draw
path's family constraint. The first version took the most-used of several variants and moved five
effect materials off their scored `effect_*` variants (blend mode lives in the variant, not the
name); caught in review, restored, and the rule restricted to the unambiguous case
(`tests/test_techset_exact_family.py`). Prepared map: 12 materials retargeted, render state from the
database (`outputs/coast-texture-fix/exact_family_changes.txt`).

**Green glints: not fixed.** The ice world materials are well formed — `wpc_lit_sm_*`, `_c`
colour, `_n` normal — and their specular maps are composites baked from Black Ops' `_q`/`_g`
images (`~~-gsnow_cliff_4_q-rgb&~-rsno…`). The glints look view-dependent, which points at those
composites. Not yet measured; the image data has to be decoded before anything is changed.

**Sea:** the substitute shader works, but the source's colour binding is a sky face, which reads
as mud under a lit translucent shader. Needs a better colour choice.

Shipped-material audit 626 checked, 0 problems. Installed: 30,164,224 bytes, sha256
`7cee06aa2696…`, backup `.bak-play-diag-20260917-004512`.

## 3aj. The freeze after restoring the zone manager: zombie mode started too late (2026-09-17, 01:20)

Restoring `_zm_zonemgr::manage_zones( init_zones )` (build `4cab75cd…`) froze the server as the
player spawned: `CODPORT_PLAY player 0 state = playing`, then fourteen `potential infinite loop in
script` and "Connection Interrupted".

**Cause: ordering, not a stock loop.** The converter appended `_zm::init()` to the end of `main`
(`BootstrapStep.at_end`), so the map started the zone manager first. `manage_zones` runs
synchronously up to `flag_wait( "begin_spawning" )`, building all 20 zones through
`coast_zone_init`; `_zm::init()` then ran `_zm_zonemgr::init()`, whose first act is
`level.zones = []`. The log shows it: the watch's first snapshot, taken just after `_zm::init()`,
reads `zones = 0`. Once spawning began, the manager looped over its 20 saved zone names with no
zones behind them, and `create_spawner_list` read `.size` of arrays that no longer existed. Why an
undefined `.size` spins rather than ends the thread (a release-VM error that doesn't take the
conditional jump) is an inference, not measured. The wiped table is measured.

Black Ops puts every `level.zombiemode_*` setting *before* `_zombiemode::main()`, and what
follows that call assumes zombie mode is running. Stock zm_nuked calls `_zm::init()` before
`manage_zones()` too. So the `at_end` placement was the wrong reading.

**Converter fix:** the zombies bootstrap now writes all three calls where the Black Ops call was
(`codport/gsc/bootstrap.py`). The first existing test's order assertion is updated, and
`test_zombie_mode_starts_before_the_zone_manager` was added. That test fails against the old
placement (init line 6, manage_zones line 4). 742 passed, 1 skipped.

**Map:** in `outputs/coast-zm-diagnostic/source/maps/mp/zombie_coast.gsc`, unified spawning and
`codport_coast_zm_init::init()` moved to directly after `_load::main()`. The disassembled shipped
bytecode confirms the order: `_zm::init` checkpoint before `manage_zones`. The threaded
`init_flinger` from the earlier startup-order fix is kept. Built 30,162,752 bytes, sha256
`56afb190…`, round-trip verified (scripts byte-identical, 88 weapons); installed, backup
`.bak-play-diag-20260917-012000`. **Not verified in game.**

**Still true after this, whatever the test shows:** `zombie_spawners = 0`. Coast's BO1 actor
spawners became script_structs, and no zombie can spawn without an actor spawner entity. Stock
zm_nuked has five (`actor_zm_nuked_basic_01/02` and `_beyes`, `actor_zm_nuked_dog`; `spawnflags 3`,
`count 9999`, `script_forcespawn 1`, `script_noteworthy zombie_spawner`). Their aitype, character,
animtree and animstatedef assets are all in the zm_nuked donor dump already. That is next.

**Verified in game (user screenshot, 2026-09-17):** `CP r1 zrl:s bs:c spn:s spw0 zn20 az1 tot0 zmb0
wpn1 playing`, with no freeze and no "Connection Interrupted". The zone-order fix holds. The zones
are built and one is active. `spw0` as expected.

## 3ak. A zombie spawner, and spawn locations tagged the Black Ops II way (2026-09-17, 05:05)

**How the two games spawn** (read from the decompiled stock `_zm_spawner.gsc`):
- **Black Ops:** each zone volume targets actor spawners, and the zombie appears at the spawner.
  `script_string riser` makes it rise; `faller` makes it drop.
- **Black Ops II:** `_zm_spawner::init` collects every *entity* with `script_noteworthy
  zombie_spawner` into `level.zombie_spawners`, and zone volumes target *structs* that are only
  locations. `do_zombie_spawn` reads the location's `script_noteworthy` tokens: `riser_location`
  rises, `faller_location` falls, anything else appears in place.

**What the port had.** codport emitted every Black Ops spawner **twice**:
1. As a `script_struct` with the source keys (`script_noteworthy zombie_spawner`,
   `codport_source_classname actor_zombie_coast_zombie_*`).
2. As a `{"spawner": group}` glTF node. The fork's `MapEntsLinker.cpp` writes this as
   `riser_location` / `find_flesh` with angles taken from the node's +Y axis: `270 0 0`, pointing
   straight up.

`zone_init` collected both copies. So every location existed twice, every copy-2 point was a riser
(walk-in and fall spots included), and each generated riser would animate at pitch 270. There were
no actor spawner entities, so `spw0`.

**Prepared-map change, `work/coast_spawners.py`** (idempotent, backups `*.before-spawners-*`):
- **Removed the 54 generated `spawner` nodes** from `map_col.gltf`: 51 zone locations, 2 for
  `beach_zone2`, 1 for George's `boss_zombie_spawner`. Mapents are written from `map_col`; the
  shipped entities were checked.
- **Location groups are taken from the zone volumes' `target`, not a name pattern.** A first pass
  matched `*_zone_spawners` and missed `beach_zone2_spawners`, including one of its fallers.
- **53 locations retagged:** `riser` → `riser_location` (23), `faller` → `faller_location` (3). The
  other 27 keep `zombie_spawner` and appear in place; they are structs, so nothing collects them as
  spawners.
- **One `actor_zm_nuked_basic_01` spawner added** with zm_nuked's own keys, next to a start_zone
  location. Where the spawner stands doesn't matter, because `do_zombie_spawn` moves each zombie to
  its location.
- **Zone:** 308 lines added between `// ---- codport: zombie spawner` markers:
  - 7 scripts: the aitype `.gsc`/`.csc`, two hazmat characters `.gsc`/`.csc`, and the head
    `xmodelalias`
  - the `zm_nuked_basic` animtree and animstatedef rawfiles
  - 31 xmodels: bodies, heads, damage and gib models
  - 268 xanims
- **Asset resolution came from the zone index:**
  - All 286 animations the animtree and state machine name exist only in zm_nuked.ff, and all 268
    that zm_nuked.ff contains are embedded.
  - The other 18 (`*_jump_down_*`, `*_climb_coast`) are missing from zm_nuked.ff as well, so the
    animtree tolerates them.
  - `codescripts/character` (common_zm), the zombie animscripts and `_zm_ai_faller` (patch_zm)
    load at runtime.
  - The `default_ai` footstep table was already shipped.

**Verified offline:**
- Link succeeded, 38,885,376 bytes, sha256 `79c35509…`. Scripts round-trip byte-identical, 88
  weapons.
- All 308 declared assets are listed in the fastfile.
- Dumped mapents: 20 zone groups and 53 locations (27 in place, 23 riser, 3 faller). 0 pitched
  angles, 0 `find_flesh` structs, and exactly one actor spawner.
- The faller path was read. Every loop in `do_zombie_fall` / `zombie_faller_do_fall` yields, and
  the states it plays (`zm_faller_*`) are in the shipped animstatedef.

Installed; backup `.bak-play-diag-20260917-050546` is the in-game-verified zone-order build.
**Not verified in game.**

**Expected limits, stated before the test:**
- These are zm_nuked's hazmat zombies, not Coast's soldier/scuba/bare-chest look; that needs a
  Black Ops character converter.
- The map has no path graph (path nodes alone crash at load, §3ag). Zombies that spawn may stand
  still or fail to reach the player.
- Not yet in the converter: the double emission, the tags, and the donor spawner are fixed in the
  prepared map only. They go into `native_world.py` / the zone writer once the game confirms the
  approach.

**In game: load refused (user screenshot).** The dialog read:

    BG_AnimStateDef_Parse: state 'zm_rise' has subState with anim
    'ai_zombie_traverse_ground_v2_walk_alta' that was not found in its animtree.
    (file zm_nuked_basic, line 346)

**Cause: a letter-case mismatch I introduced.** The zone block took animation names from the
animtree text, which spells this one `ai_zombie_traverse_ground_v2_walk_altA`. Stock zm_nuked.ff
(zone index, donor dump file name, and `zm_nuked.zone`) names the asset `..._alta`. The fastfile
shipped an asset named `altA`, and the engine's lookup of `alta` did not find it. Line 346 of the
asd is the first mixed-case name in the file; it was the only one of the 308.

**Fix:** `coast_spawners.py` now declares every asset with the exact name it has in stock
zm_nuked.ff, taken from the zone index, and asserts it for models.
- All 308 declared lines were checked against `zm_nuked.zone` line for line: 0 differ.
- Rebuilt: 38,885,568 bytes; scripts round-trip; 88 weapons.
- The fastfile lists `xanim, ai_zombie_traverse_ground_v2_walk_alta`, and all 308 assets have
  exact spelling.
- The game was still running (the error dialog), so the install waits for it to close.

**Converter rule to carry over:** a donor asset must be declared under the name its source zone
gives it, never under a spelling from a text file that refers to it.

**In game after the fix installed (sha `7b81556f…`):** the map loads, the log reads
`zombie_spawners = 1`, `zones = 20`, and there are still no zombies. The user asked for Coast's own
zombie models.

## 3al. Why nothing spawned, four translator defects, and Coast's own zombie types (2026-09-17, 11:00)

**Spawn blocker (map script).** `coast_spawn_init_delay()` clears `spawn_zombies` at
`begin_spawning` and sets it again only after George exists as an AI and has notified
`director_spawn_zombies`. George spawns through Black Ops' `_zombiemode_ai_director`, which Black
Ops II does not have; the translator removed every call into it, and `boss_zombie_spawner` is a
struct. So `round_spawning` waits in `flag_wait( "spawn_zombies" )` forever.
- **Prepared map:** the hold now applies only when `GetEnt( "boss_zombie_spawner", "targetname" )`
  exists. George is still not ported.
- **Diagnostics:** the `CP` line gains `sz:` (`spawn_zombies`) and `loc` (spawn location count).

**Four codport defects, each producing scripts that compiled and ran wrong:**

1. **Rendering dropped grouping parentheses.** `(a + b) * c` rendered as `a + b * c`; Coast's
   `(yaw < -95 || yaw > 95) && abs( z_diff ) < 50` became `yaw < -95 || yaw > 95 && ...`. Every
   translated script since the translator existed was affected.
   - **Fix:** `ast.py` restores parentheses from the precedence table, which is now shared with
     the parser. Unary operands and field/index targets are handled too.
   - **Proof:** codport parsed and re-rendered stock `_zm.gsc`, `_zm_spawner`, `_zm_ai_faller`,
     `_zm_zonemgr` and `_zm_powerups`, and gsc-tool compiled each to **byte-identical bytecode**.
2. **Opcode builtins deleted as unavailable (119 removals on Coast).** The builtin index is "names
   stock scripts call but never define". gsc-tool's T6 compiler turns `gettime()` into
   `OP_GetTime`, so the name never appears as a call.
   - `GetTime()`, `abs()` and `vectortoangles()` were removed from Coast; the director's 30 s
     cooldown became `undefined - spawner.last_spawn_time`.
   - **Measured opcode set** (compile + disassemble): `gettime abs vectortoangles anglestoforward
     anglestoright anglestoup angleclamp180 vectorscale getfirstarraykey getnextarraykey isdefined
     waitrealtime waittillframeend` → `script_index.OPCODE_BUILTINS`, honoured by `is_builtin`.
3. **Renames missing.** Black Ops' `realwait` is Black Ops II's `waitrealtime` (`OP_RealWait`;
   `realwait` compiles to an unresolved call), and `vector_scale` is `vectorscale`. Both were
   deleted; both are now RENAMED in `api.py`. The rain-loop freeze of §3ah came from deleting
   `realwait`.
4. **Script-named models never converted; character scripts never shipped.**
   - The dependency graph is built before scripts are translated, and only translation filled
     `precached_models`.
   - `SCRIPT_DIRS` had no `xmodelalias`.
   - `SKIP_DOMAINS` skipped `CHARACTER` as a "source library".
   - Result: Coast's aitypes had `character\c_zom_soldier::main()` removed as unavailable, and 39
     of the 42 zombie models (heads, hats, damage and gib parts) were never converted.
   - **Fix:** `gsc/model_refs.py` reads `precacheModel`/`setModel`/`attach`/`detach` literals and
     every literal of an `xmodelalias/` script at ingest. `xmodelalias` is ingested, and
     `CHARACTER` is no longer skipped; `_shadows_stock_script` still refuses a path Black Ops II
     ships.

`tests/test_translation_fidelity.py` adds 20 tests:
- rendering, plus a gsc-tool bytecode-equivalence test;
- opcode builtins, plus a gsc-tool re-measurement of `OPCODE_BUILTINS`;
- the renames, ingest model references, the graph closure, and the character domain.

Run against the old renderer, 9 of them fail, including the bytecode test. Suite: 762 passed,
1 skipped.

**Coast's own zombies in Black Ops II form.**
- **Skeleton:** c_zom_soldier_body and zm_nuked's c_zom_dlc0_zom_haz_body1 have the same 73 bones
  by name (read from the GLB skins), so zm_nuked_basic's animations drive Coast's bodies.
- **Why the BO1 aitypes can't be used:** Black Ops' aitypes have `animTree = ""` and no state
  machine.
- **`work/coast_zombie_types.py` writes:**
  - Black Ops II aitypes pairing Coast's characters with `zm_nuked_basic`, with Coast's health;
  - client aitypes;
  - client characters rebuilt in Black Ops II's model-keyed gib form from Coast's own gib data.
- It also replaces the hazmat spawner with one spawner per Coast type, and takes the translated
  characters, head/hat alias lists, 42 models and 4 gore materials from codport v33, a fresh
  port with the fixes above.
- **Merge:** `work/coast_merge_v33_scripts.py` three-way-merges v33's translations into the
  prepared map's hand-edited scripts. It identifies "ours" by compiling candidates against the
  shipped bytecode, and stops on any conflict.

**Build (2026-09-17 11:33).**

- **v33 re-port** (same BO1 source, fixed converter, about 5 min):
  - `GetTime()` and `abs()` restored, and the grouping parentheses restored.
  - Removed calls down from 148 to 124.
  - All 42 Coast zombie models and their gore materials converted.
  - v33 independently reproduces the prepared map's zone-order fix and zone manager rename.
- **Merge:** 24 scripts. Every "ours" was identified by bytecode match.
  - 5 hand-edited scripts had conflicts (12 hunks). All were reviewed and kept the prepared side;
    the reasons are recorded in the script.
  - The merge restored `character\c_zom_*_player::main()` calls.
  - `work/coast_check_calls.py` checks every namespaced call against the zone plus Black Ops II's
    script index. It found those 4 unresolved, so the 4 player characters and their models ship
    too. Result: 0 unresolved.
- **Zombie types added:**
  - 3 Black Ops II aitypes and their client halves, 3 client characters, 3 characters, 3
    xmodelalias lists, 4 player characters.
  - 46 models, 29 materials (4 gore + the player characters'), 163 files.
  - Zone block of 406 lines. The hazmat spawner, aitype and models were removed; the
    zm_nuked_basic animtree, state machine and 268 animations were kept.
- **Verified offline:** 43 scripts compiled and round-trip byte-identical. All 406 block assets
  are in the fastfile under exact names; 88 weapons.
  - Mapents: exactly `actor_zombie_coast_zombie_{barechest,scuba,soldier}`, 53 locations, 0
    `find_flesh`.
  - Link warnings: only the 11 missing effects every previous build had.
  - 38,469,888 bytes, sha256 `39bd9f8c…`.
- **Install** waits for the game to close. **Not verified in game.**

**In game (user screenshot, 2026-09-17 ~13:50): zombies spawn.** Round 18, several zombies and a
corpse visible. Two faults: every zombie is **solid black**, and they only come **out of the
ground**, never through a barrier.

## 3am. Black dynamic models: one falsy zero in the light grid (2026-09-17, 14:00)

The mystery box and the corpses are black as well, while the world's baked surfaces look right.
Black Ops II lights world surfaces from the lightmap and *everything else* -- actors, players,
dropped weapons, script models -- from the light grid, so "static right, dynamic black" is a grid
fault, not a material one. Ruled out first:
- Coast's `mc/mtl_c_zom_soldier_body` is identical to stock zm_nuked's hazmat body material in
  shader (`mc_sw4_3d_char_cloth_4z8fq5wu`), texture semantics, camera region, sort key and flags.
  Stock character materials use the same Black Ops slot *names* (`Diffuse_Map`, `Normal_Map`,
  `SpecularAndGloss`); what matters is the `semantic`, and ours are right.
- All six zombie textures are in the fastfile.
- The grid payload is sane: 52,001 samples, decoded DC 0.199 to 0.570, spatially varying.

**Cause.** The grid is walked along `rowAxis` and `colAxis`. `collect_light_grid` read them with
`int(section.get("colAxis") or 1)`, and **0 is falsy**, so a real 0 became 1. Black Ops'
zombie_coast has `rowAxis 1, colAxis 0`; the side-car recorded `1, 1`, naming axis 1 twice. No
stock Black Ops II map does that: mp_nuketown_2020 1/0, mp_dockside 0/1, mp_raid 1/0. Every grid
lookup therefore asked the wrong question, and everything lit from the grid came out black.

**Fix:** `codport/bo2/lightgrid.py` reads the axis and sun fields with an explicit None check.
`sunPrimaryLightIndex` had the same trap. Two regression tests added (21 pass in that file).

**Prepared map:** `work/coast_lightgrid_fix.py` rebuilds `map_lightgrid.bin` from the v33
extraction and proves only the axis changed -- the payload is byte-identical and the one header
field that differs is `colAxis`, 1 → 0. Rebuilt 38,470,144 bytes, sha256 `29cb9149…`; the linker
reports "ported light grid: 52001 samples, 93220 entries". Installs when the game closes. **Not
verified in game.**

**Barriers, not yet fixed.** 27 of the 53 spawn locations spawn in place, and in stock Black Ops II
those sit outside a window: the zombie appears there and then *traverses the barrier* to get in,
which needs the path graph, the traversals and the `exterior_goal` wiring. Without a path graph a
zombie at such a spot cannot come in, which is exactly what "only out of the ground" looks like.
The 23 riser locations need none of that, which is why they are the ones working. So this is the
pathing work, not a separate bug.

## 3an. What porting the path graph needs (measured 2026-09-17, 14:20)

From the log of the zombie session (flushed on exit): rounds advance (round 2, `zombie_total` 7,
up to 8 alive and falling as they die), no missing xmodel, xanim or animstatedef, and the
remaining `Could not load` lines are other maps' HUD icons, other gametypes' rawfiles and the 10
known dropped weapons. So the zombie pipeline itself is complete; movement is what is missing.

**Where the hole is.** `GameWorldMpLinker::linkGameWorldMp` writes an empty graph: `nodeCount 0`,
`originalNodeCount 0`, `visBytes 0`, `smoothBytes 0`, `nodeTreeCount 0`, 128 blank nodes and null
`pathVis`, `smoothCache` and `nodeTree`. That is why §3ag's path-node entities crashed at load:
the engine walked node links against a graph that had none.

**The source has one.** Black Ops' zombie_coast.ff lists `gameworldsp,maps/zombie_coast.d3dbsp`,
and that asset carries the designer's node graph, including the links a zombie uses to come
through a barrier.

**The layouts are close** (`T5_Assets.h` vs `T6_Assets.h`):
- `pathnode_constant_t`: same fields in the same order, except T5's `spawnflags` is 16-bit and
  T6's is 32-bit, and T5 carries `wChainId`, `wChainDepth`, `wChainParent`, which T6 dropped.
- `pathlink_s`: T5 `fDist, nodeNum, disconnectCount, negotiationLink, ubBadPlaceCount[4]`;
  T6 adds `flags` and widens the bad-place array to 5.
- `pathbasenode_t` is origin plus type in both.

**What it takes, in order:**
1. A T5 `GameWorldSp` dumper. `ObjWriterT5.cpp` has
   `// REGISTER_DUMPER(AssetDumperGameWorldSp, ...)` commented out, so nothing dumps it today,
   and the extraction has no path data at all.
2. A T5 → T6 node/link conversion in codport, the same shape as the light grid side-car.
3. Filling `PathData` in the world compiler from that side-car: nodes, basenodes, and then
   `pathVis`, `smoothCache` and `nodeTree`, which are baked data the source may not carry in a
   portable form and may have to be rebuilt.
4. Re-emitting the path-node entities, which must agree with the compiled graph.

Visual Studio 2022 and the fork's generated solution are present, so the C++ side can be rebuilt
as earlier sessions did.

## 3ao. The path graph, ported (2026-09-17, 16:20)

All four pieces are built and Coast's real graph is in the map. **Not verified in game.**

**1. A dumper for Black Ops' graph** — `ObjWriting/Game/T5/World/GameWorldDumperT5.{h,cpp}`,
registered in `ObjWriterT5.cpp` where `// REGISTER_DUMPER(AssetDumperGameWorldSp, ...)` had been
commented out. It writes `gameworld.json` plus `path_nodes.bin` (76-byte records),
`path_links.bin` (12) and `path_vis.bin`, resolves the five script-string name fields to text,
and flattens the tree pool to indices.

**2. Black Ops' zombie_coast graph, measured.** 2,291 nodes, 24,552 links, 655,799 visibility
bytes, 855 tree structs, 100 distinct node names.
- **Node types:** 2,173 `pathnode`, **59 `negotiation_begin` + 59 `negotiation_end`** — the
  traversal pairs a zombie uses to climb through a barrier. All 59 carry an animscript.
- 86 nodes have a targetname, which is what `zone_init` looks up
  (`getnodearray( barricades[k].target, "targetname" )`).
- **The tree is one tree**: all 855 structs are reachable from entry 0, and its 428 leaves name
  each of the 2,291 nodes exactly once (427 branches + 428 leaves). So `nodeTreeCount` counts
  the whole pool, not a number of roots — the first model was wrong and was corrected.

**3. The conversion** — `codport/bo2/pathdata.py`, `map_pathdata.bin` (1,151,172 bytes for
Coast). Node and link records field by field; the pool carried whole with the root at 0; the
visibility table verbatim; `smoothCache` null, link `flags` 0 and the fifth bad-place counter 0,
because Black Ops has none of them.
- **A real trap caught:** the `nodeType` enums diverge at 0x8–0xA. Black Ops'
  `COVER_WIDE_RIGHT`, `COVER_WIDE_LEFT`, `COVER_PILLAR` are Black Ops II's `COVER_PILLAR`,
  `AMBUSH`, `EXPOSED` at the same numbers. `T5_TO_T6_NODE_TYPE` maps the two wide types onto
  plain right/left cover and keeps pillar at its new value. Everything a zombie uses agrees in
  both games (`PATHNODE` 1, negotiation 0x11/0x12).
- Refusals rather than a broken graph: a link past the node count, a node naming links it does
  not have, a tree leaf or branch out of range, a missing name, a pool that does not start at
  the root, more than 65,535 nodes, or a node type Black Ops II lacks.
- `tests/test_pathdata.py`: 17 tests.

**4. Filling `PathData`** — `GameWorldMpLinker::loadPortedPathData`, read by
`BSPCreator::readPathData`. `nodes`/`basenodes` allocated with the engine's 128 spare entries,
names interned through a new `AssetCreationContext::GetZone()`, tree children as pointers inside
one array. Falls back to the old empty graph when a port carries none.

**Build:** both tools rebuilt (Win32 Release) and installed to `tools/oat-world/` with
`.bak-pre-pathdata-20260917-161621`. Two build notes for next time: the templater's custom build
step fails under MSBuild (pre-generate it and use `-t:Build`, never `-t:Rebuild`), and a new
source file needs `premake5 vs2022` re-run before it is compiled.

**Map:** rebuilt, 38,839,552 bytes, sha256 `77e4fa0c…`. The linker logs
`Path graph: ported 2291 nodes, 24552 links, 855 tree structs, 655799 visibility bytes`.

**Also measured:** stock Black Ops II maps keep path nodes as **entities as well** as the
compiled graph — mp_raid's mapents has 706 `node_pathnode` and 22 `node_negotiation_begin`/`_end`
pairs. This port ships the graph only. If AI still does not move, matching stock by emitting the
entities is the next lever, and §3ag's crash is explained: entities with no graph behind them.

**A T6 dumper too** — `ObjWriting/Game/T6/World/GameWorldDumperT6.{h,cpp}`, so what a port
*shipped* can be read back out of the fastfile rather than trusted from the compiler's log, and
so a stock map's graph can be read for comparison.

**Still true:**
- George is not ported.
- There is no path graph, so zombies may not walk.
- These fixes live in the prepared map: the Black Ops→Black Ops II aitype conversion (the donor
  animtree plus the source character) and the George gate. The aitype conversion belongs in the
  converter next.

## 3u. Blending: sort keys (measured; fix planned for v26, not in v25)

* Stock mp_nuketown_2020 orders static surfaces by material `sortKey` **inside every draw range**:
  0 descending steps in lit (4 → 9), litTrans (12 → 30 → 38 → 40), emissiveOpaque (4) and
  emissiveTrans (12 → 30 → 40). The fork linker's reorder is by range only, keeping source order
  within a range, so decals and blend layers draw in arbitrary order against each other.
* codport overwrites the source sort key (`materials.SORT_KEY`: opaque and alpha test → 4, every
  blend → 44). Port v24 area51: 37 alpha-blended lit materials at litTrans/**4** (the opaque key;
  stock uses 12–40), 13 unlit multiply decals at emissiveTrans/**44** (stock 12/30; 44 appears on
  no stock world material). `wc/a51_dec_glass_broken` (`wpc_unlitdecalblend_add`) sits in
  litOpaque/44, where stock puts unlit additive surfaces in emissiveTrans/40.
* Black Ops and Black Ops II share the sort-key table. Of 90 materials with the same name in the
  area51/nuked sources and stock nuketown, 80 have the same key (4 opaque, 12 decal, 48 effect,
  0 distortion). The 10 that differ: alpha-tested lit (`t0`) 4/14/29 → **9 in litOpaque**, and
  43 (decal) → 40 (litTrans). Stock alpha-tested world materials are litOpaque/9 (176 lit
  surfaces); ours are litTrans/4.
* The stock technique-set database explains the region errors as well. Same-body `wpc_` sets
  differ in use: `wpc_lit_sm_t0c0n0s0_weef63f3` is litOpaque/9 on 4 stock materials, and
  `_1w68692e` is litTrans/12 on 1 decal. `_world_counterpart` took the first by name.
  `wpc_unlitdecalblend_add_j26wq580` has no stock use, so Black Ops' `lit` passed through.
* **Implemented in source; not yet in a built map.**
  - `MaterialConverter._pick_world_variant` chooses by decal-ness against stock use.
  - `_sort_key_for(profile, material, region)` keeps the source key when stock uses it with the
    set and it suits the region (opaque regions only keys < 12); otherwise it takes the set's
    most-used suitable key.
  - `_camera_region_for` infers regions for sets with no stock use: unlit blend → emissiveTrans,
    unlit → emissiveOpaque, lit blend → litTrans.
  - Fork linker: stable sort by (range, material `info.sortKey`). OAT rebuilt 10:33, exit 0.
    Not installed yet: the codport GUI (dist\codport\codport.exe, PID 18268) was open.
  - Audit: `check_surface_draw_ranges` blocks descending sort keys inside a range.
  - Tests: `test_material_draw_order.py` (5), `test_output_audit.py` (+1).
* Offline replay on the v25 world materials with the real database (region/key: count):
  - area51: litOpaque 4:78, 9:12; litTrans 12:18, 14:1, 40:7; emissiveTrans 12:14;
    emissiveOpaque 4:3; none 4:1.
  - nuked: litOpaque 4:80, 9:2; litTrans 12:9, 40:2; emissiveTrans 12:6, 29:1;
    emissiveOpaque 4:2; none 4:2.
  - No 44 remains, and no blend sits at the opaque 4.
* Sort-order check on real dumps:
  - stock nuketown: 0 descending steps of 5,090 checked;
  - v25 nuked: 0;
  - v25 area51: 1 (`wc/a51_dec_glass_broken` litOpaque/44 before `wc/a51_hangar_metal_03` 4).

## 3j. Runtime zone sets — zombies observed, Plutonium ffotd added

* `%LOCALAPPDATA%\Plutonium\storage\t6\main\console_zm.log` (r5346, 2026-09-14 23:15,
  `devmap zombie_coast`): Loading fastfile patch_zm, plutonium_zm, code_post_gfx_zm,
  ui_zm (later unloaded before the map), ffotd_tu17_zm_147, common_zm, dlc0_load_zm,
  dlczm0_load_zm, dlc1..4_load_zm, dlc0dd_load_zm, seasonpass_load_zm, mod/mod_load/mod_patch,
  then zombie_coast.
* code_pre_gfx_* loads before the storage log opens: `console_mp.log` lacks
  code_pre_gfx_mp while `Plutonium\console.log` (same MP session) has it at line 4.
  So its absence from console_zm.log is not evidence; kept.
* No `common_patch_zm.ff` exists in the install — removed from the ZM set (it was a guess).
* Both logs load Plutonium's `storage\t6\zone\ffotd_tu17_{mp,zm}_147.ff` before common_*.
  Unlinker --list: mp 17 assets (9 stringtable, 7 rawfile, 1 script), zm 15; **no
  techsets, materials or images**. v19: 0 embedded assets and 0 references overlap it,
  so v19's techset decisions are unchanged. Added to `PLUTONIUM_RUNTIME_ZONES` as a glob.

## 3k. Other ports inventory (Documents\codport)

* `mp_nuked_bo2` — T5 MP, source `Desktop\nuked\mp_nuked.ff` (+ en_). Built 09-14 23:02
  with the old pipeline (before this session's fixes).
* `zombie_coast_bo2` — T5 ZM, source `Desktop\New folder (4)\zombie_coast.ff` (+ patch, en_).
  Built 09-14 23:14. `zm_coast2..5`, `zm_coast_test` are older experiments of the same map.
* `zombietron_bo2` — T5 ZM, source `G:\...\Black Ops\zone\common\zombietron.ff`, built 09-13.
* `mp_t10_penthouse_bo2` — never built: `DETECT_FAILED`; the file's header is `IWffa100`
  (version 0x19), not a T5/T6 fastfile. Out of scope for this tool.
* `mp_area51_*` (35 dirs) — earlier iterations; superseded by `projects\mp_area51_v19`.

## 3ap. The map shipped no light grid at all (2026-09-17, 20:40)

The zombies were still black after §3am's axis fix, so the shipped file was read rather than the
inputs: `Unlinker --include-assets gfxworld` on the *installed* zombie_coast.ff reports

    entryCount 0   coeffCount 0   colorCount 0   rowCount 1   mins [0,0,0]   maxs [0,0,0]

No grid -- not even the fabricated uniform one. Black Ops II lights world surfaces from the
lightmap and everything else from the grid, so every zombie, dropped weapon and script-spawned
prop had nothing lighting it. The axis fix was real but could not matter: the grid never reached
the map.

`GfxWorldLinker::loadLightGrid` tested the *world's* bounds against the grid's uint16 coordinate
range and returned before it looked at the ported grid. zombie_coast's sky geometry reaches
x = -921,600 against a limit of -131,072, so the map failed the test. The whole event in the link
log was one line: `Lightrid mins/maxs exceeded`. Fixed by trying the ported grid first -- it
carries its own bounds, already in grid coordinates and therefore representable by construction --
and by clamping the fallback's bounds instead of refusing, since what pushes a map past the limit
is distant sky nothing stands on.

**Brightness, calibrated.** Two stock grids were dumped to see what the numbers should look like.
Band 0 per channel, minus the 0x8000 bias, median:

| map | R | G | B | exposure |
| --- | --- | --- | --- | --- |
| zm_nuked (daylight) | 7,502 | 10,869 | 11,276 | 4.8 |
| zm_transit (night) | 3,884 | 1,791 | 1,044 | 3.0 |
| zombie_coast, `SOURCE_RADIANCE_PEAK` 1.0 | 332 | 496 | 191 | 3.0 |

The source stores LDR bytes and T6 stores HDR coefficients; nothing in either fastfile records the
constant between them, and 1.0 was the honest placeholder for want of a reference. With one, the
port was 5.6x below a comparable map. `SOURCE_RADIANCE_PEAK` is now 5.5, which puts Coast's median
grid luminance (0.3R + 0.6G + 0.1B) at 2,289 against zm_transit's 2,344.

**Rows.** `rowDataStart` addresses rows in **4-byte units**, and `GfxLightGridRow` is
`u16 colStart, colCount, zStart, zCount` then `u32 firstEntry`. Read that way every one of stock
zm_nuked's 132 rows and zm_transit's 559 parses with its columns inside the grid's bounds; read
as byte or 2-byte offsets almost none do. Black Ops marks a row it stores nothing for with
`0xFFFF` -- 194 of zombie_coast's 443 -- and neither stock T6 map uses the value at all, so those
rows now point at a real empty row record appended to the row data rather than sending the engine
262,140 bytes into a 14KB buffer.

Verified in the shipped file: 93,220 entries, 52,001 samples, 443 rows all parsing as valid
records, no sentinels, every entry's primary light inside the two the port ships. Not yet
verified in game.

## 3aq. The client script VM ran out of variables (2026-09-17, 20:48)

A terminal `client script runtime error / exceeded maximum number of child client script
variables` killed a session 36 seconds in (demo length: `0H 0M 36S`). It had not happened in any
earlier session today, and the only change since was the path graph -- i.e. zombies that move.

The engine dumps the VM on the error, and the dump is specific:

    child variable allocation:
        44230: clientscripts/mp/zombie_coast::coast_water_frost_retreat
         9450: <ENGINE>
         4463: clientscripts/mp/_utility_code::struct_class_init
         2108: clientscripts/mp/_fx::createeffect
    total: 65220
    parent variables used: 16671 / 32768
    child variables used: 65536 / 65536
    num script threads: 4528

One function held 68% of the client VM's variables across thousands of live threads. Black Ops'
pattern is that each frost state ends the other: setting the water-frost client flag notifies
`frost_invade`, which a running retreat ends on, and clearing it notifies `frost_retreat`, which a
running invade ends on. That holds only while the two strictly alternate. Black Ops II delivers
the client-flag callback far more often than the state changes, and every delivery of the state
already in effect started another thread nothing would ever end.

The callback now remembers the state it last acted on, so a repeat starts nothing, and both
threads also end on one shared notify, so at most one is alive whatever the callback does. The
shipped bytecode was checked by dumping `script` assets back out of the built fastfile and
comparing byte for byte.

The pool is 65,536 child variables and 32,768 parent variables, from the engine's own
`child variables used: %d / 65536`. Useful for the next time: anything holding thousands of these
is a thread that should have ended.

## 3ar. "No guns": the mystery box could not exist (2026-09-17, 21:07)

Black Ops II's `_zm_magicbox::init` is specific about what a chest is:

    level.chests = getstructarray( "treasure_chest_use", "targetname" );
    treasure_chest_init( "start_chest" );
    ...
    if ( level.chests.size == 0 ) return;
    get_chest_pieces():  self.zbarrier = getent( self.script_noteworthy + "_zbarrier", "script_noteworthy" );
                         self.zbarrier.owner = self;      <- unconditional

Coast carries Black Ops' shape: six `trigger_use` entities named `treasure_chest_use`, each
targeting a `zombie_treasure_box` / `zombie_treasure_box_lid` pair that Black Ops' own script
moved. `getstructarray` returns none of those -- they are entities, not structs -- so
`level.chests` was empty and `treasure_chest_init` returned on its second line. No box, at any
of the six spots, for the whole game. On Coast that is most of the weapons in the map.

Ported: at each box position (Black Ops' own `magic_box_base_N` model), a `script_struct` named
`treasure_chest_use` with the chest's name and 950 cost, and a `zbarrier_zmcore_MagicBox` entity
named `<chest>_zbarrier` with the five board/animation pairs stock zm_nuked gives its own boxes.
The ZBarrier asset, `p6_anim_zm_magic_box`, `p6_anim_zm_magic_box_fake`, `zombie_teddybear` and
the nine `o_zombie_magic_box_*` animations come from the zm_nuked donor. Black Ops' own box
models are deleted by the map script at load, so one box stands at each spot instead of two.

The cost is a substitution: the box is Black Ops II's crate, not Coast's. Coast's box models are
rigged and animated for Black Ops' own script, which is not ported.

Verified in the shipped file: six chest structs (lighthouse, start, shiphouse, beach, residence,
lagoon), six zbarrier entities, the asset and every model and animation it names. Not yet
verified in game.

## 3as. Barriers need a ZBarrier too (measured 2026-09-17, 21:00)

Same class of gap, not yet ported. Coast has 32 `exterior_goal` structs, which is what
`_zm_blockers::init_blockers` collects, and each targets a `pfN_auto1` group of 218
`script_brushmodel` planks -- Black Ops' barriers. Black Ops II keeps those as
`self.barrier_chunks`, but everything that tears a barrier is ZBarrier-only:

    blocker_attack_spots():  numslots = self.zbarrier getzbarriernumattackslots();
    tear_into_building():    self.first_node.zbarrier setzbarrierpiecestate( chunk, ... )
                             animstatebase = self.first_node.zbarrier getzbarrierpieceanimstate( chunk )

With no zbarrier, `blocker_attack_spots` dies on the first line and the goal never gets
`attack_spots`, which is the "tear_into_building -> Could not find an attack spot" path. That is
why zombies only ever come out of the ground.

What a ported barrier needs, from stock zm_transit's own wiring: a `zbarrier_zmcore_BasicWoodBarrier`
entity whose targetname is the goal's `target`, six board models and their pull/repair
animations, and the `zmcore_basicwoodbarrier` ZBarrier asset. The zombie half is already here:
the zone ships all 108 `ai_zombie_boardtear_*` animations from zm_nuked. Black Ops' own planks
would be deleted by `blocker_init`, as the box models were, so this is the same substitution
trade.

## 3at. No gun, nothing to buy: two hooks Black Ops II expects a map to set (2026-09-17, 21:35)

Reported in game: "you don't spawn with a gun, you cannot buy anything". Both are map-side hooks
that Black Ops had no counterpart for, so a straight translation leaves them undefined.

**The weapon table.** `_zm_weapons::init_weapons()` is, in full:

    init_weapons()
    {
        if ( isdefined( level._zombie_custom_add_weapons ) )
            [[ level._zombie_custom_add_weapons ]]();
        precachemodel( "zombie_teddybear" );
    }

That hook is where every stock map registers its arsenal -- zm_nuked makes 40 `add_zombie_weapon`
calls in its own `custom_add_weapons`. Coast never set it, so `level.zombie_weapons` held only
the two Black Ops wonder weapons the map registers by hand, whose assets Black Ops II does not
have. Every cost, hint string, ammo price and Pack-a-Punch pairing is read back out of that
array, and the readers do not check:

    get_weapon_cost( name ) { assert( ... ); return level.zombie_weapons[name].cost; }

`init_weapon_upgrade()` walks the map's eleven wall buys and calls that on the first one, which
reads a field of an undefined entry. That error kills `_zm_weapons::init()`, and because the
map's zombie init calls each system in sequence, every step after #41 died with it. The map now
registers 38 of zm_nuked's own weapons -- verbatim names, upgrades, hint strings, costs and
voice-over keys -- kept where this zone carries the weapon.

**The starting weapon.** `_globallogic_spawn::giveloadoutlevelspecific()` gives a player whatever
`level.givecustomloadout` gives them and nothing at all otherwise. zm_nuked's is the knife and
`give_start_weapon( 1 )`. Coast now has the same.

**Four wall buys named Black Ops weapons** -- PM63, MPL, MP40, Ithaca. Remapped by class to
qcw05_zm, mp5k_zm, ak74u_zm and 870mcs_zm, all of which this zone ships.

The Ray Gun was tried and left out: Coast sells one in Black Ops and the assets are in the donor,
but the dumped `ray_gun_zm` does not parse back in ("Failed to parse weapon"), and a zone that
ships a weapon the box can roll but not give is worse than one without it.

## 3au. Window barriers, ported (2026-09-17, 21:35)

Per §3as: each of Coast's 32 `exterior_goal` structs now has a
`zbarrier_zmcore_BasicWoodBarrier` entity named by the goal's `target`, six boards with their
pull and repair animations, placed at the struct in each `pfN_auto1` group -- the foot of the
window, where Black Ops' own planks stand -- and facing the way the goal faces. The ZBarrier
asset, fourteen board models and twelve animations come from zm_transit_dr, dumped as a second
donor. Note the donor's images must be dumped as IWI: a DDS dump makes the linker fail on the
first material it shadows (`mc/global_glass`), and the donor must come *after* zm_nuked in the
search path for the same reason.

`blocker_init` deletes Black Ops' own planks itself once a zbarrier is present, so each window
ends up with Black Ops II's six boards. Verified in the shipped file: 32 barriers, 6 magic boxes,
both ZBarrier assets. Not yet verified in game.

## 3av. Two collision readings, one a red herring (2026-09-17, 21:40)

Reported: "collision is so messed up i'm like floating and stuck in a box when i spawn in".

* `brushBoundsMismatches: 7613` of 11,629 in the clipmap dump is **not** a fault. The linker
  computes `brushBounds` as `midPoint = (mins+maxs)/2, halfSize = (maxs-mins)/2`, and the dumper
  compares `midPoint +/- halfSize` against the original mins/maxs exactly. The difference is
  float round-tripping, not geometry. Do not chase it.
* What is real: under each of the four `initial_spawn_points` (-2201 783 51, -2198 867 48,
  -2112 935 47, -1988 942 47 -- identical to Black Ops' own), the highest collision triangle is
  at z = 31.1, 22.2, 17.9 and 16.5. Twenty to thirty units below where the map says to stand.
  The spawn positions are right; the floor under them is not where the player expects it.
  Unexplained so far -- the map's other ground reads correctly enough to walk on.

## 3aw. The crash the gun fix exposed (2026-09-17, 21:45)

First session with a starting weapon ended in a crash, and Plutonium's report named it:

    Exception Code: 0xC0000005
    Exception Address: 0x00577734
    last gsc error message 'loadedfx could not find effect trail/fx_trail_blood_streak -
    ensure that effect is precached in the server script ...'

`zm_death::precache_gib_fx()` is three lines and loads exactly that effect into
`anim._effect["animscript_gibtrail_fx"]`. Every stock map's main() calls it; Coast's did not, so
the handle was undefined and the first gibbed zombie played nothing at 0x00577734 -- the address
a null effect handle faults at, the same one §earlier notes recorded for PlayFXOnTag on a
DObj-less entity.

It had never fired before because the player had no weapon and could not kill anything. Fixing
the loadout is what reached it. `_zm::init_fx()` was missing for the same reason and is now
called too -- it is where `level._effect["wood_chunk_destory"]`, the eye glow, the riser dirt and
the wall-buy effects come from, all of which the new barriers use.

Worth remembering as a class: a Black Ops map's main() does not precache what Black Ops II's
shared scripts assume, and each missing precache shows up only when the feature that plays it
finally works.

## 3ax. Every effect the scripts load, audited (2026-09-18, 01:35)

A second crash at 0x00577734, now `loadedfx could not find effect
maps/zombie/fx_zombie_body_wtr_falling` -- Black Ops II's client `init_riser_fx()` loads it when
the map sets `level.use_new_riser_water` (Coast's ported client script does), and plays it when a
zombie rises from an `in_water` location. It exists in no Black Ops II zone and not in Black Ops'
Coast either.

Rather than one fix per crash: every `loadfx` in `_zm.gsc`, `_zm.csc` and all of the map's own
scripts, checked against this zone's shipped effects (minus the 11 the linker fails to build)
plus the always-loaded zones. Eleven cannot load:

| effect | resolution |
| --- | --- |
| fx_zmb_tranzit_marker_glow, fx_zombie_cola_on / _dtap_on / _jugg_on / _revive_on | shipped from the zm_nuked donor. The cola lights play when the power comes on -- the next crash, pre-empted |
| fx_zombie_body_wtr_falling | `level._no_water_risers = 1` on server **and** client, as stock zm_nuked sets it. Each side registers the `zombie_riser_fx_water` clientfield only when unset, and the two must match |
| fx_zmb_tanzit_upgrade | `level.disable_fx_upgrade_aquired = 1`; in no zone this map loads |
| fx_zmb_wall_buy_question, fx_zombie_bar_break(_lite), fx_zombie_tesla_neck_spurt | unreachable here, same as stock zm_nuked |

Audit note: zone lines carry trailing `// ...` comments, so strip them before comparing names;
a naive parse reports 75 missing effects instead of 11.

## 3ay. The 0x00577734 crashes were a missing view model, not effects (2026-09-18, 07:32)

Three crashes at the same instruction after the loadout fix. Correction to §3aw/§3ax: the effect
names in the crash reports were only the *last script error logged*, not the cause. The console
log ends right after client init every time, so the fault is at spawn, not when a zombie dies or
rises. §3aw and §3ax still closed real gaps -- they just were not this.

Read out of the full dump:

    0x577730:  mov eax,[esp+4] / movzx eax,byte ptr [eax+9] / ret     ; eax = 0
    caller 0x724cc0( ptr=NULL, &cg+0x7c998, 0x3ff, 0x40400001, ... )
    from   0x451fa0  -- the client's per-frame held-weapon draw, reached from the frame at 0x577cd0

Entity 0x3ff with first-person render flags is how the view weapon is added to the scene, and
byte +9 of a DObj is its model count: the first-person view object (arms with the gun attached)
was null. It is never built because nothing gave the player view hands. Black Ops II does that
through `level.givecustomcharacters`, called by `_globallogic_spawn::giveloadoutlevelspecific()`
just before the loadout; stock zm_nuked's sets `c_zom_player_cia_fb` and `c_zom_suit_viewhands`.
Coast never set the hook, and until the loadout fix nobody held a weapon, so nothing drew one.

Fixed by shipping those two models from the zm_nuked donor and setting both character hooks
(precached in main()). The same getter is the fault behind the older "PlayFXOnTag on an entity
with no DObj" note: 0x00577734 means "DObj is null", whatever reached it.

Things ruled out on the way, so nobody re-checks them: all 36 references of the barrier ZBarrier
are in the fastfile; the pistol's and knife's view/world/HUD models and materials are present;
no shipped model has a surface without a material; the empty visual slots in fx_null,
fx_flesh_hit_knife_mp and fx_zombie_cola_jugg_on match stock common_zm/zm_nuked exactly.

## 3az. The whole of Black Ops, indexed; the gib crash; what Coast never got (2026-09-18, 16:40)

**Sources now on hand.** OpenBLOPS (`%USERPROFILE%\Downloads\OpenBLOPS\OpenBLOPS`): a
reimplementation of Black Ops' MP exe with some SP/zombies code (`KISAK_SP`). Useful for engine
semantics, e.g. `cm_trace.h` (clipMap_t, cbrush_t, cLeaf_s), `universal/surfaceflags.cpp` (the
content-bit table), `game_mp/g_spawn_mp.cpp` (`info_volume` -> `r.contents = 0`),
`server/sv_world.cpp` + `qcommon/cm_world.cpp` (static models are **point-traced only**: player
capsules never test them in Black Ops). Player clipmask in Black Ops = `0x2818011`.

**Every Black Ops fastfile, indexed.** `%LOCALAPPDATA%\codport\zone_index_t5.json`: 158 zones
(`zone\common` 86, `zone\English` 72), 244,542 assets. Listings in `work\bo1index\*.list.txt`;
scripts, localize, stringtables and sound banks of every zombies zone plus common/patch/code in
`work\bo1src\<zone>\`.

**Coast in Black Ops is a set of zones, not one.** `zombie_coast` + `zombie_coast_patch`,
`common_zombie` + `common_zombie_patch` (the shared `_zombiemode` framework), `common`, `patch`,
`code_pre_gfx`, `code_post_gfx`, and English: `en_zombie_coast` (1 string,
`ZOMBIE_COAST_ZIPLINE_NO_ACCESS`; sound bank `zmb_coast.english`, 1,840 streamed voice aliases),
`en_common_zombie` (321 strings, `zmb_common.english`, 805 aliases), `en_patch`, `en_code_post_gfx`.
The port already used the patched Coast scripts (all 11 match `zombie_coast_patch`).

**Nothing Coast needs lives in another zombies map.** From `maps/zombie_coast` + the client script,
299 reachable scripts reference 211 models, 258 effects, 140 weapons, 265 sounds, 238 strings,
3,019 animations. Everything on Coast's own code path is in Coast's zone set; the hits elsewhere
(Thundergun getups, Zombietron boss, cod5 swimming, other maps' characters) are code paths Coast
does not take. Three sounds Coast plays (`door_deny`, `door_slide_open`, `zombie_spawn`) exist only
in other maps' banks, so they were silent in Black Ops too. Report: `%TEMP%\cc\coast_resolve.json`.

**The 0x008E8CF2 crash (08:28 on build a4102fe5; also both crashes of another tool's port built
from the same models): a gibbed limb with no physics preset.** Same five-frame chain in all three
dumps (`0x54A743 -> 0x65EB90 -> 0x6A39E0 -> 0x590D90 -> 0x8E8C70`). 0x65EB90 fills a 0x54-byte
physics-object record and stores `[model+0xd8]` (XModel physPreset) or a fallback at +0x38;
0x8E8C70 reads the preset's fields at +8/+0xc/+0x10 and faults on null. All three Coast zombie
types throw the same six limb models (`gibSpawn1-4`); Black Ops gives those "gib", stock Black Ops
II does too, and codport's converter read the preset (`CollisionInfo.physics_preset`) but never
wrote it -- 327/327 ported models had none. (The 08:28 full dump was truncated -- stream directory
zeroed -- so code bytes were read from another dump of the same exe build.)
* Coast build: `work/coast_physpresets.py` -- 14 models get their Black Ops preset name back
  (6 limbs "gib", 8 props); 8 presets shipped from Black Ops II zones of the same name (values are
  Black Ops II's: the OAT fork has no T5 PhysPreset dumper -- substitution).
* codport: `ModelConverter._physics_preset` writes `physPreset`; new `codport/bo2/physpresets.py`
  resolves every named preset (zone_raw -> search paths -> runtime zones -> stock zone dump,
  cached in `donors/physpresets/<zone>`), `MDL_PHYSPRESET_UNRESOLVED` is an ERROR; wired into
  `pipeline.build()`. Tests `tests/test_physpresets.py` (5).

**Zones were written twice.** `add_zombie_zones` emits a zone node per player volume; the OAT
compiler turns it into an `info_volume` with a box brush (contents 0x1, `*492..*558`) plus a
`player_respawn_point` with no origin, while `add_entities` carries the real volume too. 134
volumes vs 67. `work/coast_dedupe_zones.py` removes the 67 zone nodes (every zone keeps its real
volume). Not yet fixed in codport's `add_zombie_zones`.

**Collision re-checked against Black Ops (installed a4102fe5).** World brushes 10,915 = 10,915,
soup 63,884 = 63,884 with identical per-triangle contents (the ocean is 0x20 water in both), floors
within 4 units at 2,289/2,289 path nodes, 0 port-only barrier routes, 0 spawns in solid. The
"floating / stuck in a barrier" report of 15:48 was on the other tool's mod
(`mods/call_of_the_dead`), not this build. Open question: static models collide with players in
Black Ops II but only with bullets in Black Ops (2,654 placements).

**Built and installed 16:37: sha256 `13f533cb13cf…`** (backup `.bak-pre-physpreset-*`). Linked exit
0 with the same warnings as a4102fe5; the dump shows the 6 limbs -> "gib", 13 presets, 67
info_volumes, 13 respawn points. Not yet played.

**What the port still lacks from Coast's own zones** (the translator carried only the map scripts):
`_zombiemode_ai_director` (+csc) = George Romero -- his aitype ships but nothing runs him and his
spawner was dropped; `_zombiemode_player_zipline`; `_zombiemode_ai_faller`; the weapons
`_zombiemode_weap_humangun` (V-R11), `_sniper_explosive` (Scavenger), `_sickle`,
`_nesting_dolls`, `_sticky_grenade`; the `zmb_coast` sound banks (all Coast audio, including the
English voice lines); the 7 box-only weapon strings from the Black Ops II table do not exist in
Black Ops II's English zones (harmless unless a wall buy uses one).

## 3ba. Props solid to players, blank textures, perks that could never power on (2026-09-18, 19:45)

User report on 13f533cb: floating, can't buy, no perks, guns do nothing, zombies don't target,
barriers you can walk on, reflective map, green/blue-neon lighting (screenshot: flat opaque ocean,
cyan ship windows, glossy snow).

* **Outside scripts in every game.** `storage/t6/scripts/dex_*.gsc` (Dex-BO2, the user's own tool)
  loads into every map: ADS + Melee opens its window, which sets move speed 0.0001 and disables
  weapons -- a stuck player with a gun that does nothing, and Black Ops II's buy triggers refuse a
  player whose current weapon is "none". Freecam is only reachable from its menu. `raw/scripts/zm`
  also has `ranked.gsc` (Plutonium's), `t6_devgui.gsc`, and `zzz_*.csc` that exit on other map names.
  Left in place (user's own files); the new diagnostics log `DEX_WINDOW_OPEN` / `DEX_FREECAM`.
* **Props are player collision in Black Ops II, bullet collision only in Black Ops** (OpenBLOPS:
  `CM_ClipMoveToEntities_r` walks sectors for entities only; static models are point-traced only).
  Of Coast's 2,870 prop collision placements, 773 touch no Black Ops world collision at all and
  1,245 touch less than half: icebergs (1178 x 1188 x 547), cliffs, ice rock clusters, chains,
  pipes. `work/coast_prop_collision.py` rewrites the 160 models' player-solid bits (0x1, 0x10,
  0x10000) to CLIPSHOT|CLIPMISSILE 0x2080, the contents of Black Ops' own 3,268 bullet-clip brushes.
  Shipped: 2,654 placements, all 0x2080.
* **99 materials had blank textures** (`$white` colour, `$black` spec): every perk machine,
  Pack-a-Punch, weapon world models, lightning/snow/foam/light-ray effect sprites. Black Ops keeps
  those pixels in `main/iw_*.iwd` (58 archives, 21,583 images, 4,650 sounds, 1,165 weapon files,
  24,453 English files); the material converter's `_resolvable_images` dropped them before
  `texture_closure` (which does search the IWDs) ran. `work/coast_material_textures.py` filled 227
  slots with 129 images from the IWDs, 0 unrecovered.
* **Perks.** `_zm_perks::init` starts `turn_<perk>_on` only for perks whose
  `level.zombiemode_using_<perk>_perk` is set; triggers wait for `<perk>_power_on`. Coast set only
  marathon/divetonuke/deadshot (Black Ops ran the rest by default), so Jugg, Speed, Double Tap and
  Revive could never be bought. `level.machine_assets` (bottle, off/on model) is filled only for
  flagged perks. `work/coast_perks.py`: all flags + Pack-a-Punch, a custom vending precache naming
  Coast's own Black Ops machines, the 8 `_on` machine models from the extraction with 12 materials,
  bottles/knuckle crack/HUD icons from zm_nuked and zm_tomb donors. PhD Flopper not done (needs
  Origins' `_zm_perk_divetonuke` + its client script). Deadshot drinks from the Double Tap bottle
  (its colour map is in an image pack the Unlinker cannot read). Substitutions recorded in
  `outputs/coast-perks/perks.json`.
* **Donor weapon files that do not load back**: zm_nuked's dump writes two notetrack pairs per line
  (its keys contain spaces); OAT's `ParseAsArray<2>` wants one pair per line. Fixed in the donor
  (backup `weapons.bak-notetracks-*`): 10 weapons, **including ray_gun_zm** -- the "Failed to parse
  weapon: ray_gun_zm" of 3at. `tag_flash`'s exported GLB has three root joints ("Skins must have
  exactly one common root node"); parented to tag_origin in all three donors (backups
  `.bak-skinroot-*`). The Ray Gun is back in the zone and the weapon table (Nuketown's row).
  Note: an extra `--add-asset-search-path` does NOT override a donor's copy of the same file.
* **Diagnostics** (`codport_detail_watch`): every buy-trigger use + the player's score/weapon/perks
  4 s later, every hit on a zombie, each zombie's target/state, and every 2 s what the player stands
  on (bullet and player-physics traces). Reaches the log only on a clean exit.
* Built 19:44, linked exit 0, no new warnings, installed **`400c5798f880…`** (backup
  `.bak-pre-perks-*`). Not yet played.

## 3bb. Guns, targeting, floating: three root causes, and donors that replaced the map (2026-09-18, 22:40)

All measured from CODPORT_DIAG logs of the user's sessions, then fixed and relinked.

* **Bullets could not hit zombies**: OAT builds `XModel::partClassification` from a
  `partclassification.csv` on the search path; there was none ("Could not load part
  classification", 522x per link), so every bone was hitloc "none". The OAT fork's XModel dumper now
  writes `partClassification` (bone -> hitloc) for any game; Coast ships Black Ops' own table
  (159 bones from 578 models of zombie_coast + common_zombie) as `zone_raw/.../partclassification.csv`.
  Verified in game: `zdmg MOD_PISTOL_BULLET loc torso_upper ...`.
* **Zombies never targeted anyone**: Black Ops II's `zombie_think` goes straight to `find_flesh` only
  when the spawn point's `script_string` is "find_flesh"; Black Ops keeps that in the rise point's
  `script_noteworthy` and raises riser spawners at random `<zone>_spawners_rise` points. The earlier
  conversion put riser_location points at the spawner actors' positions (`script_string "riser"`).
  `work/coast_rise_points.py`: 44 rise + 4 fall points -> `<zone>_spawners`/`riser_location`
  (find_flesh 41, barrier 7), 26 wrong points removed. Rise fx fall back to dirt (same field).
* **Floating / invisible walls = collision partitions.** Black Ops II collides players with each
  collision partition's hull. The OAT fork grouped `trisPerPartition` (6) consecutive triangles of a
  material surface -- a surface holds every triangle of that material map-wide -- so hulls spanned
  hundreds of units of air (off-plane p95 301 units vs stock 50-57). Players stood "on world 1022"
  where no brush, triangle or prop exists. Fix (OAT fork): optional `BSP/map_partitions.bin`
  ("CPCP", v1, u32 counts) read by BSPCreator; ClipMapLinker builds partitions from it, never across
  a surface. Coast ships Black Ops' own 12,271 partitions (port order keeps each contiguous:
  12,271 runs); result identical to Black Ops (off-plane median 1.2, p95 55.1, max 1110).
  **User confirmed collision fixed.**
* Death froze: zm_nuked_basic.asd's `zm_death` names ch_dazed_{a..d}_death, which nothing the
  linker follows referenced -> added. (19 Coast traversal anims it names are in no donor; later.)
* Barriers: stock zm_transit puts `exterior_goal` 3 units behind its ZBarrier, 4 lower; Coast's were
  48 units out (Black Ops' reach-in distance), so the repair trigger was outside the window.
  `work/coast_barrier_goals.py` moves them. (`nodes 0` per barrier is normal: Coast's windows have no
  negotiation nodes in Black Ops either.)
* Entity models had **no collision at all** (the world dump only covers static-model collision):
  perk machines, doors, box, lever. OAT fork's XModel dumper now writes `codportCollision`
  (contents + collSurfs) for T5/T6; `work/coast_entity_model_collision2.py` gives 26 entity-only
  models Black Ops' collision (static props stay bullet-only 0x2080).
* **Donors replaced the map's own assets**: `--add-asset-search-path` folders were searched before
  the project's zone_raw, so 23 models (Jugg/Speed/Revive/Stamin-Up machines + lit), 109
  materials, 184 images, 37 techsets came from zm_nuked instead of Coast. OAT fork `Linker.cpp`:
  project paths first, donors after. Linked clean, no new warnings.
* Donor weapon files: zm_nuked's dump writes notetrack pairs two per line (its keys contain spaces);
  normalized in the donor (backups kept) -- the Ray Gun loads and is back. `tag_flash`'s GLB had
  three root joints; parented in all donors.
* Installed `e75e240661c4…`. Not yet played. Open: box lid/cycle, perk HUD icons, board
  functionality after the goal move, and the visual/content list.

## 3bc. Overnight 2026-09-19: images that never shipped, box spin, barriers 40 units off, PhD

Work list from the user (asleep): box lid / identical spin guns, perk icons, cyan windows, green
lighting, water, reflections, George, ziplines, fallers, PhD, Black Ops guns, Coast sound.
Everything below is built, linked clean and installed; **none of it has been played yet**.

* **Pixels never reached the game (root cause of the invisible perk icons, and likely of the black
  view hands and black boards).** A Black Ops II usermap's fastfile carries only image headers;
  Plutonium streams pixels from `usermaps/<map>/images/<name>.iwi`. Every install since 09-17
  copied only the `.ff`, so 647 of the 1,756 images the build references had no pixels in game:
  all 7 perk HUD icons (`specialty_*_zombies`), every perk bottle, the view hands
  (`viewarm_zom_suit_*`), the barricade boards (`p6_wood_plank_rustic01_*`), 621 zm_nuked donor
  textures. `work/coast_sync_images.py` now copies, for every image the built fastfile lists, the
  same file the linker read (same search order), replacing stale ones with a backup. After sync a
  dump from the install folder resolves 1,753/1,756 (the rest: two Radiant placeholders and one
  thermal composite). **codport's installer must do this too** (open).
* **Box spin showed only the M1911.** Black Ops II spins box guns client-side: the ZBarrier's rise
  pieces switch model at the 41 `switch` notetracks of `o_zombie_magic_box_weapon_rise`, choosing
  from `addzombieboxweapon()` registrations made by the client's `include_weapon(w, in_box)`.
  Coast's client list was frag + M1911. Now mirrors the server box list (27 weapons);
  Tazer Knuckles and the two non-box ballistic knives taken out of the box as in stock.
  (`work/coast_box_weapons.py`)
* **Box lid**: ZBarrier asset, entity keys, model (lid = 701 verts on `j_hinge`) and the nine
  animations are identical to stock zm_nuked (animations byte-identical); the same animation loader
  drives the zombies' walk cycles, which are not in common_zm. No static cause found; a watcher
  logs each chest's ZBarrier state and piece states (`box <name> state ... 2:opening`) to the log.
* **Barriers 40 units off** (screenshot: intact boards floating beside the frame). Measured on stock
  zm_transit: the window frame sits 35-44 units in FRONT of its ZBarrier, centred, 31 below it;
  the goal 3 behind. Coast's ZBarriers stood at the window, so boards drew ~40 units past it.
  Yaw was right for all 32. `work/coast_barrier_place.py`: zbarrier = window - fwd*40 (z +6),
  goal = zbarrier - fwd*3 (z -4) -> goals now ~5 units from Black Ops' own.
* **PhD Flopper**: Origins' custom perk scripts (`_zm_perk_divetonuke.gsc/.csc`, unmodified) on
  Coast's own machine (`vending_divetonuke`, the same names Origins uses); registered before
  `_zm::init` on both sides; the map's own vending precache now runs custom perks' precache (stock
  does it at the end of `default_vending_precaching`). Bottle, icon (from Black Ops' IWD), explosion
  fx, vision file. As in Origins: triggers on fall impact (Black Ops II has no dive).
* **"Unreadable" Origins images were a load-order artefact**: zm_tomb's images live in
  `dlczm4.ipak`, which the Unlinker opens only for a zone that names it; `--load dlc4_load_zm.ff`
  first finds 1,924 images instead of 721. The 1,203 missing ones were added to the zm_tomb donor.
  Deadshot drinks its own bottle again.
* Perk icon diagnostic: after each machine use the log gets `perkhud num_perks .. active[..] fields
  perk_juggernaut=1 ...` (server-side `getclientfieldtoplayer`).
* The `CP r3 ...` gameplay summary no longer prints in the kill feed; log only.
* Installed `6196ddf59fec…` + 643 images (+3 refreshed, backup `images.bak-20260919-020056`).

**Later the same night (all built, linked clean, installed; none played yet):**

* **Green patches = packed specular maps read as colour.** Black Ops binds images named
  `~$black-r&$white-r&$black-r&…` / `~$black-r&<image>…` as specularMap of its `…s0x0` techniques
  (201 bindings): R and B black, G white or a mask, A = gloss -- a channel-packed map. Black Ops II
  reads specular RGB as a colour, so cliffs, ice, snow and floor tiles reflected pure (0,255,0).
  `work/coast_packed_spec.py` rewrites the 34 bound images as neutral grey (56/255 x G, a dielectric
  reflectance) keeping gloss. The exact Black Ops use of G is not known from its shader; this keeps
  the mask and drops the colour.
* **Reflection probe.** The OAT BSP linker hard-coded one probe with `,$black` (a 2D texture where the
  world shaders sample a cube). Fork change: optional `BSP/map_reflection_probe.json` names the probe
  image and its mapType/semantic/category (measured on stock zm_nuked: 5 cube / 1 / 1, now also
  written by the world dumper as `imageInfo`). Coast ships its own Black Ops outdoor probe
  (`_reflection_probe1`, storm sky/sea/ship) as a 256x256 DXT1 cube IWI (`work/coast_probe_iwi.py`,
  v27 layout: mips smallest first, six faces per mip). Expected to remove the cyan glass (the glass
  colour map is plain grey; the cyan came from reflection) -- not verified in game.
* **Sea**: colour map was a sky-box face (the flat tan plane) and specular `$black`; now dark slate,
  ~90% opaque, glossy specular so `ocean_waves_bump` reflects the probe (`work/coast_sea.py`). Not
  animated.
* **Fallers**: Coast's own Black Ops `_zombiemode_ai_faller` (in zombie_coast.ff) is the same logic as
  Black Ops II's `_zm_ai_faller` (ceiling emerge, swipe, drop after an attack or 20 s). The four
  `<zone>_spawners_fall` points are now `faller_location` (`work/coast_fallers.py`); all faller
  anims/states are in the zone and zm_nuked_basic.asd.
* **Ziplines**: Black Ops rode a `misc_freefall` vehicle along an info_vehicle_node spline. Ported onto
  a script_model moved node to node at Black Ops' node speeds (mph x 17.6), chains baked into
  `<target>_codport_path` structs; gate on line 1 waits for `start_beach_group` + a ship-front flag;
  jump detection by leaving the ground moving up (Black Ops II has no `jumpbuttonpressed`); landing on
  a free land spot. Not ported: third-person zipline anim, rumble, POI, V-R11 riders, hint.
  (`work/coast_ziplines.py`)
* **Sound**: Coast's two Black Ops banks rebuilt as Black Ops II banks (`work/coast_sound.py`):
  zmb_coast.all 1,963 of 2,152 entries, zmb_coast.english all 1,840 voice lines. Black Ops audio:
  streamed = IWD files with a 2,096-byte `snd_asset` header, all MS-ADPCM with **512-sample blocks
  (262 bytes/channel)** -- wrapped as standard MS-ADPCM WAVE, ffmpeg -> 48 kHz FLAC; loaded WMA
  frames wrapped as xWMA (packet = data size / seek-table count; every bitrate that decodes cleanly
  gives identical PCM). 32 WMA files (footsteps, gear, one gib) do not decode; their aliases are
  dropped. Duck/Context columns were Black Ops hashes in decimal -> cleared. OAT's T6 asset type is
  `soundbank`, not `sound`. Banks (32 MB sabl, 203 MB + 320 MB sabs) installed to
  `usermaps/zombie_coast/sound/` -- **unverified that Plutonium reads usermap banks from there**.
  Voice aliases are `vox_plr_<n>_<category>_<variant>`, the pattern Black Ops II's `_zm_audio` builds.
* Installed `63738ed49f5e…` (+ sound). Rollback without sound: `.bak-pre-sound-20260919-054846`.
* **Strings**: of the 52 `&"..."` keys the map's scripts use, 41 are stock Black Ops II text; 4 come
  from Black Ops' English files (zipline gate, V-R11, sickle, Scavenger) as `localize,zombie_coast`
  (`work/coast_strings.py`); 7 exist in neither game (box-only Black Ops II weapon hints copied from
  zm_nuked's registrations -- never shown -- and one Black Ops flamethrower hint).
* OAT fork Linker/Unlinker rebuilt for the probe side-car and installed to `tools/oat-world`
  (backups `*.bak-pre-probe-*`).
* **Final install of the night: `a90d6e9bf47f…`** (+ 3 sound banks in `usermaps/zombie_coast/sound/`,
  images synced). Every build in between is kept as `zombie_coast.ff.bak-pre-<step>-<time>`.

Not done: George (Black Ops' director AI is animtree-driven; Black Ops II AI runs on ASD state
machines -- needs his animations converted T5->T6 and an ASD), Black Ops' own guns (needs a T5 weapon
def -> T6 converter, T5 XAnim -> T6 conversion for view anims, view models), the Coast strings
(`&"ZOMBIE_COAST_..."`, not in any zone).

## 3bd. Into codport itself (2026-09-19, 11:40)

The Coast fixes above were one-off scripts in the Coast workspace. Moved into the tool, with tests
(801 passed, 1 skipped), and `dist/codport/codport.exe` rebuilt and smoke-tested (previous build kept
as `dist/codport.bak-<time>`):

* **Images from extra search paths** (`codport/bo2/linked_images.py`, `Pipeline.build`): after a link
  with a donor, every image the fastfile lists that came from a search path is copied into
  `zone_raw/<zone>/images`, which both installers ship. `BUILD_IMAGE_NO_PIXELS` warns for any with no
  .iwi anywhere. Test: `test_linked_images.py`.
* **Sound banks in the usermap installer** (`Install-ToPlutonium.ps1`): `.sabl`/`.sabs` the linker
  writes next to the fastfile go to `<map>\sound\`.
* **Packed specular maps** (`ImageConverter._neutral_packed_specular`): `~$black-r&...` images with
  black R and B become neutral grey specular, gloss kept, before the cache check so existing projects
  re-encode. Test: `test_packed_specular.py`.
* **Hit locations** (`codport/bo2/partclass.py`, model stage): every zone with models gets
  `partclassification.csv` -- source models' own `partClassification` over Black Ops' 159-bone human
  table (embedded; PyInstaller ships no data files). Test: `test_partclass.py`.
* **Reflection probe** (`codport/bo2/reflection_probe.py`, native world): the brightest real
  `_reflection_probe*.dds` cube from the source dump -> `codport_reflection_probe.iwi` + 
  `BSP/map_reflection_probe.json` (stock fields 5/1/1). Byte-identical to the Coast one on Coast's
  dump. Test: `test_reflection_probe.py`.
* **Collision partitions** (`CollisionMesh.partition_runs`, native world -> `BSP/map_partitions.bin`):
  each soup triangle carries its exact source partition; runs follow the emit order the linker builds
  (materials first-seen, source order, chunked; checked on a built clipmap) and break at partition
  changes, chunk boundaries and 255. On Coast's source world: **identical** to the shipped file that
  fixed the floating (12,271 runs, 63,884 triangles). Test: `test_collision_partitions.py`.

Still Coast-only (not yet in codport): sound bank conversion (MS-ADPCM/xWMA -> FLAC banks), string
collection, and the zombies script-level fixes -- client box weapon list, perk flags on both sides,
PhD, rise/faller points, barrier placement, ziplines, perk machine collision -- plus IWD texture
recovery for blank materials and entity-model collision.

## 3be. Sound and strings into codport (2026-09-24, 02:00)

* `codport/convert/source_audio.py` (+ `tests/test_source_audio.py`, 10 tests): the source map's own
  banks rebuilt as Black Ops II banks. Streamed audio from the install's IWDs (`snd_asset` header,
  MS-ADPCM), loaded audio from the Unlinker fork's `sound_raw/*.msadpcm|.wma` + `sndpkg.json` codec
  headers; ADPCM wrapped as WAVE, WMA as xWMA (first bit rate that decodes to the exact frame count),
  ffmpeg to 48 kHz FLAC. Rows with enum values outside T6's tables (SoundConstantsT6.h) are dropped,
  not left to fail the bank; `Duck`/`ContextType`/`ContextValue` cleared on every row; reverbs copied;
  duck lists not (they would name `.duk` files that do not exist). Gated to `t5` (the only engine
  whose containers were read) and to ffmpeg being present -- otherwise the old alias substitution
  runs unchanged. Hooked in `_convert_sound` before `build_original_audio`; built aliases are
  excluded from substitution.
  - New: layout ties. 5,000 frames are 2,560 bytes both as ten 256-byte blocks and as nine 262-byte
    blocks + a partial; the layout whose every block opens with a coefficient index 0-6 now wins
    (found by the end-to-end test; cannot change Coast, whose 262 layout decoded cleanly).
  - **Coast check** (real v33 extraction, 210 s): 2,424 FLAC byte-identical to the installed ones,
    same file set, same 32 WMA failures; English CSV and reverbs identical. `.all` CSV differs only in
    72 rows with no FileSource, where codport writes `""` and the Coast script had left `"0"` (the
    loader hashes `"0"` as a name; `""` reads as 0 = no duck).
* `ffmpeg` is now a Toolchain tool (vendored `tools/ffmpeg`, PATH, `C:\ffmpeg\bin`, Program Files,
  WinGet link); optional; capability `decode_source_audio`.
* `codport/convert/strings.py` (+ `tests/test_strings.py`, 7 tests): keys from `&"KEY"` in original +
  translated scripts; "already defined" = the English counterpart of every `runtime_zones` zone for
  the mode (+ Plutonium's `en_plutonium_*`); text from the map's own extracted strings, then the
  source game's shared `en_common*`/`en_patch*`/`en_code_*` zones (mode's own first), then Black Ops
  II stock map zones. Zones dumped once with `--include-assets localize` and cached by size+mtime in
  `%LOCALAPPDATA%\codport\strings_cache.json`. Written as `english/localizedstrings/<zone>.str` +
  `localize,<zone>`; no text added at all when Black Ops II's own strings cannot be read.
  **Coast check:** same 4 keys, same text as the installed file; same 1 key defined nowhere
  (`ZOMBIE_FLAMES_UNAVAILABLE`).
* Suite 821 passed / 1 skipped. `dist/codport/codport.exe` rebuilt (338 MB, smoke test ok, doctor
  shows `decode_source_audio yes`, both modules in the PYZ); previous build `dist/codport.bak-20260924-015637`.
* Neither is verified in game: whether Plutonium loads usermap banks from `<map>/sound/` is still open.

Still Coast-only: the zombies script-level fixes (client box weapon list, perk flags on both sides,
PhD, rise/faller points, barrier placement, ziplines, perk machine collision), IWD texture recovery
for blank materials, entity-model collision.

## 3bf. The zombies layer into codport (2026-09-24)

A fresh codport port of a Black Ops zombies map had none of the Coast hand fixes: no gamemode (no
rounds), no weapon table, no loadout, no box, no window ZBarriers, no actor spawner (no zombies),
risers at spawner positions. Now generic, each verified against Coast's shipped state:

* `codport/gsc/zombies_adapter.py` (map server + client main): `gamemode_callback_setup` +
  zclassic/zstandard/dvar registration; `default_game_mode`/`default_start_location`; `init_fx` +
  `precache_gib_fx` after the map's own effects; weapon table = stock zm_nuked rows
  (`zombies_weapons.STOCK_REGISTRATIONS`, 40, verbatim) for weapons the zone carries, map's own
  hook chained after (its values win); map registrations of weapons not in the zone commented out;
  box = map's own `include_weapon` choices, else stock zm_nuked's (`STOCK_OUT_OF_BOX`); client
  `include_weapons()` rewritten to the server's box; `givecustomloadout`; `_no_water_risers` on
  both sides; CIA body + suit arms (donor) when present. **Coast check:** compiles; registrations
  identical to shipped (39); box differs only in R-870/B23R, which stock keeps out and the Coast
  script let in (deliberate).
* `codport/bo2/zombies_perks.py`: machines from `zombie_vending(_upgrade)` triggers; flags on both
  sides (on for equippable, explicitly 0 for flags the map set that cannot be equipped);
  `custom_vending_precaching` with the map's own machine models; `zm_collision_perks1` solid
  machines when a runtime zone has it (it does: 118 runtime xmodels). Black Ops' own `_on` models
  (already harvested from common_zombie, never converted) are now graph roots. Second donor
  zm_tomb (Stamin-Up/Deadshot/Mule/PhD bottles+icons) dumped once when such a machine exists;
  PhD as Origins' custom perk (`_zm_perk_divetonuke` scripts, enable on both sides before
  `_zm::init`, bottle, icon, two effects, vision) only when every piece ships. DLC donors now
  dump with `--load dlcN_load_zm.ff` (`DLC_LOAD_ZONES`) so their ipak images come too.
* `reflow_notetrack_maps`: donor weapon files one notetrack pair per line (idempotent, every
  use). Reproduces the 2026-09-18 in-place fix byte-for-byte (10/10 files). Without it a fresh
  donor loses the Ray Gun and the bottles.
* `codport/bo2/zombies_entities.py` + `ensure_zbarrier_donor` (zm_transit: both ZBarriers,
  byte-identical to the hand dumps): chest struct + `zmcore_MagicBox` per Black Ops chest (trigger
  -> lid -> origin -> box chain, nearest-box fallback), Black Ops box models dropped at conversion;
  window ZBarrier 40 out / 6 up from the window struct, goal 3 behind / 4 below (stock zm_transit).
  **Coast check:** all 76 placements match the shipped glTF within 0.6 units.
* `codport/bo2/zombies_ai.py`: zombie types = the map's own character + health on stock
  `zm_nuked_basic` (anim refs decompiled from the donor's `zm_nuked_basic_01`, 272; the tree has
  18 more and spells one differently), client aitype, client character with the map's own gibs;
  spawn layout: spawner-position risers/fallers removed, `<zone>_spawners_rise/_fall` points
  retagged (find_flesh as Black Ops said), one actor spawner per type; the compiler's `spawner`
  nodes (upward risers) no longer emitted when this runs. **Coast check:** all 9 generated
  scripts compile and are token-identical to the shipped ones; George correctly excluded.
* Validators: donor-supplied assets no longer "not written" (the repair loop had removed the
  perk icons from the zone) and no longer DEP_MISSING_REFERENCE.
* Linker searches every donor (`extra_donors`), not just the weapon donor.

Tests: test_zombies_adapter (7), test_zombies_perks (6), test_zombies_entities (4),
test_zombies_ai (2), test_weapon_notetracks (1), test_donor_validation (2).

Coast's own copy of `_zm::init` / `_zm_blockers` (codport_coast_zm_init/_blockers) is **not**
needed: diffed against decompiled stock, its only functional change is a `blocker_attack_spots`
fallback for windows with no ZBarrier (spots from the plank chunks); every window now gets one,
so stock's path applies. The rest is CODPORT_BLK/ZM diagnostics and loop-form differences.

Also generic now:

* **Blank textures** (`materials._archived_images`): a binding to an image the source game's IWDs
  hold is kept (index of all `images/*.iwi` names, read once), because `texture_closure` recovers
  it before the first link; one that then fails to convert gets the slot's filler
  (`_blank_unrecoverable`) instead of being left for the repair loop to drop the material.
  codport's own v34 still had `$white` on the Juggernog machine's colour map.
* **Collision, Black Ops zombies sources only** (`ModelConverter._black_ops_zombies`): static
  props bullet-only (player bits -> 0x2080); entity-only models get their own `codportCollision`
  (solid); a model a `trigger_use` targets, or `elec_switch`, gets none (use traces) -- except
  behind `zombie_door*`/`zombie_debris*`/`zombie_airlock*`. **Coast check:** 333 of 335 shipped
  models agree; the two left are the fuse box (Coast quest, nothing targets it) and the Black Ops
  box base (removed at conversion anyway). Multiplayer unchanged: its evidence points the other way
  (§3l, 57% coverage on mp_area51).
* `maps/zombie/fx_zmb_tranzit_marker_glow` shipped from the donor (loaded unconditionally).
* A donor folder codport did not build (the hand-made `donors/zm_tomb` Coast's link uses) is left
  untouched; codport builds `zm_tomb.codport` beside it.
* `zombies_entities._anims` counted `barrieranimtime`'s "1" as an animation, so v36 thought the
  donor lacked the box; fixed and tested.

* **Per-map fixes** (`codport/gsc/map_patches.py`): exact-anchor text patches + entity hooks for
  causes that are one map's own logic, each with its measured reason; a missing anchor is reported
  (MAP_PATCH_ANCHOR_MISSING), never guessed. zombie_coast: the George wait (no zombie ever spawned),
  flinger init threaded, ziplines (script_model ride + path structs baked from the vehicle nodes --
  identical to the shipped 10 structs), client frost guard (VM exhaustion at 36 s). All seven
  anchors match codport's own translation once; patched scripts compile; idempotent.
* **Sea** (`techsets.SCREEN_ONLY_FAMILIES`): a `wc/`/`mc/`/world material can no longer be matched
  to compositefx/postfx/cinematic/filter/pass families -- codport's v34 still gave the sea
  `compositefx_watersheeting` (lens water, flat grey). Coast's invented sea colour is not ported.
* **Validators**: SCRIPT_FILE_MISSING searches every donor (PhD scripts); DEP_MISSING_REFERENCE
  counts image/material/xmodel/rawfile/mapents entries actually written into the project or a
  donor as supplied (the 145 archive images texture_closure recovered were flagged).

**v37 (fresh codport convert of Black Ops' own zombie_coast.ff, 2026-09-24):** linked, 40.55 MB.
6 chests + 32 windows with ZBarriers (12 Black Ops box models removed); 3 zombie types + 3 actor
spawners, 44 rise / 4 fall / 27 in-place locations; perks on Black Ops' own lit machines (all
`_on` models converted); zm_tomb.codport donor built with dlc4 (Deadshot bottle colour map, PhD
icon present); 207 archive images recovered; adapter applied to both scripts. Blocked only by the
two validator false positives above (fixed after it).

**v38 (same, with every fix above), 2026-09-24:** built in one pass, no blocking findings,
40.61 MB, project `Documents/codport/zombie_coast_bo2_v38` (not installed). Coast patches applied
on both sides and both zipline paths baked; Juggernog's material now binds its own IWD colour and
spec maps (was `$white`); model collision 160 bullet-only (= shipped) / 14 solid / 194 none; the
sea now gets `mc_lit_sm_r0c0n0x0` (it is drawn by a model) with its sky-face colour -- no longer lens
water, but expected to read as a flat lit plane. Suite 853 passed / 1 skipped;
`dist/codport/codport.exe` rebuilt (338 MB, smoke ok, all new modules in the PYZ); previous build
`dist/codport.bak-20260924-032353`.

Still not done: George Romero (director AI), Black Ops' own weapons, the third-person zipline ride,
Coast's sea colour. Nothing here is verified in game.

## 3bg. Lighting 1:1 from both executables (2026-09-24)

Everything below was read out of t6zm.exe (capstone) and Black Ops' own shaders/OpenBLOPS, not
tuned by eye. All in codport + the OAT fork, with tests (911 passed).

* **Light grid** (`bo2/lightgrid.py`, side-car v2): Black Ops' 56 grid colours are *packed* (12-bit
  sqrt luminance + two 6-bit chroma shares, R_DecodeLightGridColors), not RGB. T6 reads `colors`
  when coeffCount is 0 (0x7576d4), decodes (b/255)^2*32 (0x755810) into the same 4x4x4 cube in the
  same slot order (0x75ef70). Carried exactly (~1% = 8-bit rounding). The old coeff encoding was
  half T6's ((u16/65535)*32-16, 0x755740) -- the 5.5x fudge is gone.
* **Exposure** (`bo2/exposure.py`, `BSP/map_exposure.json`): Black Ops hdrControl0.x = e/8, T6 =
  2^-(e+2) (0x7281e9; code const 0x7B). Coast 0.45 -> 2.15 stops (+1.755 LUT offset -> 3.907).
  Exposure volumes: T6 control = count-1 in bits 8-15, first plane in 16-31, inside where dot <= 0
  (0x727f60); Black Ops the opposite. 11 Coast volumes ported; 200k random points agree.
* **Grade** (`convert/bo1_grade.py`): Black Ops = Hable curve (W=8) on 8*scene^2 then the film
  (postfx_color); T6 = soft shoulder above 0.75 on sqrt(4*scene^2) then a 32^3 LUT built from the
  world's lutMaterial image through the vision's vc_ grade (hdr_bloom_apply, hdr_create_lut2dv).
  The base LUT holds Black Ops' curve+film exactly (<1 8-bit step); the vision files are neutral
  (main) or a fitted matrix+gamma+saturation (poweron 1.2, rovingeye 1.1, lighthouse 0.8 steps).
  The offset puts Black Ops' white at LUT texel 29.
* **Reflections**: T6 divides every probe reflection by the probe's lightingSH (v8 =
  1/max(SH.n, 0.1)); the fork wrote zeros -> x10. Now SH = 1/8 (Black Ops' factor for
  envMapParms.x = 1, 88% of Coast's lit materials) and the cube stored linear. **Specular alpha is
  roughness in Black Ops and gloss in T6** (probe LOD 8a vs 4-4a, power 2^(13(1-a)) vs 2^(13a)):
  `convert/gloss.py` inverts it inside the DXT blocks (DXT1 -> DXT5 alpha 0); the probe's level k
  holds Black Ops' level 2k so blur matches.
* **Fog** (`convert/fog.py applied_fog`): Coast's createart fog never runs; the client exterior
  trigger's does, via setVolFogForClient (not in T6). Both games blend fog before exposure, so
  Black Ops' values are T6's once exposure is exact. Interior (lighthouse/ship) fog volumes: not yet.
* **Primary lights** (`bo2/primary_lights.py`, `BSP/map_primary_lights.json`): all 92 carried with
  their indices. T6 types: omni 5 (Black Ops 3!), roundness = attenuation.w, dAttenuation
  saturated (all Coast attenuations are constant), falloff/aAbB/cookies identical (0x784740 vs
  r_draw_shadowablelight). Light defs dumped from Black Ops (new T5 GfxLightDef dumper), A8 gobos
  kept A8. Surfaces/props/grid keep the source light index. Light regions not carried yet.
* **Brush models**: their surfaces are entity-local; world_geometry baked all 616 at the map origin
  (the "boards facing the wrong way"). Now each drawn script_brushmodel is a script_brushmodel_gfx
  entity with its own surfaces and its source brushes as collision.
* **Light-grid hero tweak** (r_lightGrid*): T6 applies it exactly as Black Ops (0x75f5a0) and stock
  art scripts set it every load, so it is no longer stripped.
* **Tools**: codport runs `dist/codport/_internal/tools/oat-world/*` (toolchain.json), not
  `tools/oat-world` -- both must be updated.

## 3bh. Probes, weather fog and the sea from both executables (2026-09-24, later)

* **All reflection probes** (`bo2/reflection_probe.py`, fork `loadReflectionProbeData`): the side-car
  lists every source probe in index order (`probes`: image + origin) and the probes the source cells
  list (`cellProbes`); surfaces and props keep their source probe (`codport_probe` extras; groups
  split by probe). v42 dump: 3 probes at Black Ops' origins, cell [1, 2], surfaces 1068/152/21 on
  probes 1/2/0 (source 86.6/11.8/1.5%), all 4,751 props on exactly their source probe.
* **Linker crash** (v41, 0xC0000409): `addClassNode` converted an int extra to std::string. The fork
  skips `codport_*` keys and dumps non-strings; codport writes entity extras as strings.
* **Weather fog** (`gsc/client_fog.py`): Coast runs a 180 s clear / 120 s blizzard cycle
  (`manage_blizzard`, client flag 2): clear fog 500/1700 everywhere; in the blizzard 120/250 outside
  and lighter fogs in the lighthouse and three ship parts, switched by 45 client triggers
  (spawnflags 128, which stock zm_transit uses too). Black Ops II has no setVolFogForClient (a
  leftover string only), but t6zm.exe's csc table has `setclientvolumetricfog` (0x7cd750: setVolFog's
  18 values in setVolFog's order, colour and scale kept apart, transition ignored) and
  `switchtoclientvolumetricfog(lcn)` (0x7cdcc0: applies it with a zero-length transition). The
  translator now rewrites the call to a helper written into the script that steps Black Ops' fade.
  The link check and script index take these builtins from `bo2/exe_builtins.py` (read from the
  exe's tables), since no stock script calls them. The port had the blizzard's exterior fog
  everywhere, all the time.
* **The sea** (`convert/water.py`): 83 world surfaces, `wc_cod7water_cp_vg_co`, had become a lit
  model shader with a skybox face as colour. Black Ops II kept the shader: `wpc_cod7water_*` in ten
  stock maps, reading its inputs by the same R_HashString hashes as Black Ops' material.
  `wpc_cod7water_5w0zwq7z` (mp_takeoff) reads every input Coast has but waterColorF and the vertex
  bob, including the custom reflection cube. Disassembled, both games compute
  `cube(R)^2 * waterCustomReflectionProbeScale * fresnel(waterControlVar0.zw)` plus
  `lerp(waterColorN, waterColorS, N.V) * lightmap * (1 - fresnel)`, output `sqrt(c * exposure)`;
  only Black Ops' screen refraction is missing. Coast's own values are carried unchanged; render
  state from stock `wpc/water_pool_takeoff`; the technique set embeds from mp_takeoff.
* **Fire-flicker lights (not done)**: Coast's 14 dropped `light` entities are `fire_flicker` lights
  (pl# 29, 30, 35...; def white_light; script_intensity/delay ranges). Stock zm_transit has the same
  entities. Black Ops II's `clientscripts/mp/_lights` (patch_zm, called from `_fx`) makes every light
  struct a light and runs a flicker only for types a map registers (`register_light_type`); patch_zm
  registers none. The port now carries `white_light` as a real lightdef asset, so `makelight` would
  find it, but without Black Ops' own fire_flicker routine (in Black Ops' common `_lights.csc`, not
  in the local dumps) keeping them adds steady lights already baked in and re-opens the
  makelight/MakeMixerLight init path. Left dropped.
* **Link check**: `launchragdoll` (zombie_coast_flinger.csc) is in t6zm.exe's client method table
  (0xc631d0); added to `exe_builtins`. The exe has ~15 builtin tables (functions/methods, both VMs,
  some shared); reading them all for the link check is the next step.
* **v43** (fog + sea + probes): linked 47.8 MB, audit ok (script_link 0 problems), installed
  2026-09-24 19:38 (backups `*.bak-pre-v43-20260924-193806`); `dist/codport` rebuilt (379 MB,
  previous `dist/codport.bak-20260924-193839`). Not verified in game.
* **v43 in game: crash at load** (user, 2026-09-24 19:56; dump
  `plutonium-r5346-t6zm-2026-09-24_07-56-58`). 0xC0000005 at 0x6d64a5 reading 0xc, right after
  `Could not load vehicle "misc_freefall"`. 0x6d6360 is DObjGetHierarchyBits(obj, bone, partBits),
  called from G_DObjCalcBone (0x477340: Com_GetServerDObj, skeleton check 0x54e540, the entity
  handler's controller at 0xd421f4, DObjCalcSkel 0x525750); the bone argument was **-1**. Cause:
  the four zipline `script_vehicle`s (vehicletype misc_freefall, model tag_origin) shipped as
  vehicles. The 09-19 build had demoted them to script_origin only because tag_origin was not yet
  an available model; once it was, they shipped as vehicles. Black Ops II has no misc_freefall, falls back to
  defaultvehicle_mp (the only vehicle in the zombies runtime zones), and that definition's tags are
  not on tag_origin. Fix: a script_vehicle is kept only if a runtime zone holds its vehicletype
  (`entity_vehicles_available`, from the zone index); otherwise it is a named script_origin, as
  before. The output audit now blocks on `vehicletypes_unavailable` (replayed on v43: 4 x
  misc_freefall). No script uses the zipline vehicles; the zipline ride is a script_model.
* **v44** (v43 + the vehicle fix): linked 47.8 MB, audit ok (0 vehicle types unavailable, 0 script
  link problems), zipline_vehicle_0..3 ship as script_origin. Installed 2026-09-24 ~20:30 (ff only;
  images and sound identical to v43), sha256 ab58b965... `dist/codport` rebuilt. The v43 project
  moved to `G:\codport_archive\zombie_coast_bo2_v43_crash_vehicle`. Not verified in game.
* **v44 in game: `Unresolved external : "isspectating" with 0 parameters in
  clientscripts/mp/zombie_coast_player_zipline.csc`** (user screenshot). The link check passed it:
  it knew builtins by name only. What the game really does (t6zm.exe r5346, linker 0x4f03e0): each
  compiled script's import table (header +0x20 offset, +0x36 count; entries name u16, namespace u16,
  refs u16, params u8, flags u8 -- kind = flags & 0xf: 1 reference, 2 call, 3 thread, 4 method,
  5 method thread; 0x10 developer) is resolved against the builtin tables first, then script
  functions. Tables are {name, id, min, max, handler, dev}; chains: server functions 0x4ad040
  (0xd42bc8 x334, common 0xc6acc8 x220), client functions 0x666590 (0xd3b038 x250, 0xd3c838 x91),
  server methods 0x486120 (player, script mover, vehicle, hud, helicopter, actor, entity, 0xd44b18),
  client methods 0x539c40 (0xc62c90 x166, 0xc63ca8 x46). Fewer params than min, or not found anywhere
  -> Unresolved external (fatal; the game stops at the first failing script, so zombie_coast.csc's 8
  more IsSpectating() calls were next). More than max -> "Too many parameters", counted but not
  fatal (extras ignored). Plutonium patches the dev-only check out (0x4f04bd, 0x4f0609), hooks the
  four lookups (its own builtins) and raises the error as ERR 6. Read from the v43 crash dump's
  memory vs the exe.
* **Fixes:** `codport/bo2/exe_builtins.py` reads the tables from the user's exe (addresses per exe
  sha256, t6zm and t6mp); `script_link` reads import tables and resolves in the engine's order
  (problems: unqualified, too_few, call_type; warnings: too_many); new `ScriptLinkValidator` runs it
  after every build; the audit reports it too. `codport/gsc/signatures.py`: client
  `x IsSpectating()` -> `isspectating( x getlocalclientnumber() )` (9 calls); server
  `ent PlaySound(alias, notify)` -> `playsoundwithnotify` (Black Ops' handler t5sp 0x7f45d0 reads
  the notify; the egg skits wait on it); `RandomFloat(10, 30)` -> `RandomFloat(10)` (both games read
  only the first argument: t5sp 0x784130). Black Ops' tables (t5sp.exe) carry no argument counts
  ({name, handler, dev}); its handlers check their own.
* **v45** (v44 + signatures): audit ok; exact link check over 188 reached scripts (50 map
  scripts): 0 problems, 0 extra-argument warnings. Installed 2026-09-24 (ff only; images and
  sound identical), sha256 d075184e...; dist/codport rebuilt (930 tests). v44 project moved to
  `G:\codport_archive\zombie_coast_bo2_v44_isspectating`. Not verified in game.
* **v45 in game: `Server Disconnected - EXE_CLIENT_FIELD_MISMATCH`.** The engine prints both
  registration sets and the difference: client toplayer 19, server 17 -- `powerup_bon_fire` and
  `powerup_instant_kill_ug` "not registered on the server". The client's
  `_zm_powerups::add_zombie_powerup` (patch_zm) registers every powerup's field when
  `level.zombie_include_powerups` is unset; Black Ops' client script never includes any, the
  server includes nine. Every other stock registration is gated by map settings each side reads in
  its own VM (`_no_navcards`, riser flags, `disable_deadshot_clientfield`,
  `_no_equipment_activated_clientfield`, `disable_blackscreen_clientfield`, `uses_gumps`,
  `zombiemode_using_*_perk`, include_powerup/include_buildable lists). Fix: the adapter's client
  half includes exactly the server's powerups (`clientscripts\mp\zombies\_zm_utility::include_powerup`
  before `_zm::init()`); `clientfield_gate_mismatches` compares every gate in the two finished
  scripts and the conversion reports `ZM_CLIENTFIELD_GATE_MISMATCH` (fatal). Coast's own
  setclientflag/register_clientflag_callback use is the separate client-flag system, not fields.
* **Sound banks never loaded** (same log: `ERROR: sound bank failed to load zmb_coast.all. You
  have a build problem.`, also `.english`). Plutonium r5346 hooks the bank path (t6zm.exe
  0x5cb520 -> 0x12c049a0 in the bootstrapper) and looks for `<zone>.<language>.sab[sl]` via
  0x12c042c0 in `<fs_game>\`, `usermaps\<map>\` and `zone\` (std::filesystem joins; strings "{}{}",
  "usermaps", "zone"), else `<exe dir>\sound\`. Never `usermaps\<map>\sound\`, where the 09-19
  install and Install-ToPlutonium.ps1 put them. Installer fixed (beside the fastfile); installed
  banks moved to `usermaps\zombie_coast\`. The banks are byte-identical to 09-19's.
* **v46** (v45 + client powerups): audit ok, exact link check 0/0; installed (sha256 65c5cac1...),
  banks beside the ff; dist rebuilt. v45 project -> `G:\codport_archive`. Not verified in game.
* **v46 in game: connected (client fields matched), then crashed** (dump
  `plutonium-r5346-t6zm-2026-09-24_10-20-22`): 0xC0000005 at 0x77c253 on a render thread,
  searching hash 0x6e971968 (= waterLoNormalScroll). 0x77c210 binds a pass's material arguments:
  constants (type 0/6) are looked up in `material->constantTable` (32-byte entries) walking FORWARD
  FROM THE LAST MATCH with no bound (0x77c257 stores the position); textures (type 2) the same way in
  0x77c150 (16-byte entries, returns the match). Arguments come in ascending hash order, and every
  stock material stores both tables ascending by hash. codport's sea had constants in name order
  (and textures too): after waterNormalScrollSpeed the search for waterLoNormalScroll ran off the
  table. Of v46's 1,074 materials only the sea was out of order. Fix: `AssetSchema.apply_defaults`
  sorts every material's constants and textures by R_HashString (`material_entry_hash`); water.py
  emits hash order; output audit `material_argument_tables` blocks on any table out of order or
  missing a hash its technique set binds (replayed on v46: exactly the sea's two tables; 0 missing,
  0 unverified).
* **v47** (v46 + material table order): audit ok (1,074 materials ordered, 0 missing; script link
  0/0); installed (sha256 91db05d3...); dist rebuilt (933 tests). v46 project -> G:\codport_archive.
  Not verified in game. Non-fatal in the v46 log: `CScr_PlayFX: invalid entity for local client 0`
  (a client effect on an entity not yet in the snapshot), `vision/undefined.vision`.
* **v47 in game (user, 2026-09-24 night):** plays. Reported: sound "crackly / distorted / static";
  window boards off and "turned sideways"; George missing; glowing blue boxes in the doors;
  buyable barriers invisible; invisible barriers in the water.
* **Sound = format.** The banks load now (`SOUND Header load success ... usermaps\zombie_coast\`).
  Every stock loaded bank (`.sabl`: cmn_root, zmb_common, zmb_tomb, mpl_common) stores format 0,
  raw 16-bit PCM; only streamed `.sabs` hold FLAC (8). OAT writes `.flac` as 8 and `.wav` as 0
  (stripping a fixed 44-byte header). Coast's 468 loaded sounds were FLAC. `source_audio.audio_name`:
  loaded and primed rows -> canonical 44-byte WAV, streamed -> FLAC. Audit `loaded_sound_banks`
  blocks on non-PCM `.sabl` entries (v47: 468; v48: 3 primed ones, fixed).
* **Invisible props = shader.** 19 two-layer snow materials (`mc_sw4_3d_dual_auto_blend`: icebergs,
  ice rocks, containers, the debris lifeboats...) matched BO2's editor-only `tools_z8z5e5q6`: the
  debris you buy was invisible, the icebergs in the water invisible but solid (their player clip is
  world brushes), and the container doors (metal + trims on tools) the likely "glowing blue boxes".
  Fixes: `tools` in SCREEN_ONLY_FAMILIES; `offsetShadowmap` is not a decal (85 materials); unnamed
  slots use filename semantics in the signature; and the matcher ranked on the score *after*
  clamping to 0.95, so every strong candidate tied and the shortest name won (`mc_lit_sm_r0c0`,
  colour only, on 93 materials) -- it now ranks on the raw score and caps only the reported value.
  v48: iceberg/containers/ice rocks -> `mc_lit_sm_r0c0n0s0_zqq1fze7` (298 stock users).
* **Boards.** BO2 boards rest at the collision model's `tag_board_1..6` (ZBarrier frame: forward
  27.5-33.5, side -16..9, up 10-52; mean (30.8, -1.2, 33)); stock places the ZBarrier 44 behind and
  8 above its struct, but BO1's struct sits on its planks, so the old placement put the boards ~7
  outside and ~7 high. ZBarriers now go where that mean lands on BO1's plank centre (31 of 32
  windows), in the struct's full orientation. Every barrier asset (ZBarrier def, board models,
  anims) is byte-identical to stock and the entity keys/layout match zm_transit; BO1 planks and
  clip are deleted by `blocker_init` once a ZBarrier exists. "Turned sideways" is not explained by
  any of that -- needs a screenshot.
* **George** (`codport/gsc/director.py`, `zombies_ai` bosses): his aitype becomes a BO2 one on
  zm_nuked_basic (his body has all 73 zombie bones + 27 face/ponytail), no gibs; his spawner stays an
  actor spawner of his type (never a zombie_spawner). Behaviour from BO1's director + Coast scripts:
  rises from the sea at `start_boss_spawner` 6 s after spawning begins, calm/walk; shot or next to a
  player -> angered (vox, light sound, sprint); angered ground slam (90 dmg, 256 radius, visible,
  not prone, 5 s); water calms him; 250,000 damage per player defeats him (drops free perk + max
  ammo -- Wunder Waffe/Death Machine not carried), walks to the nearest open water exit and sinks;
  returns after the next round when defeated, else 60-300 s, at a random open re-entry point.
  Immune to Insta-Kill/Nuke, not counted in rounds. Not carried: his own animations, zombie buffs,
  V-R11 reaction, the stage light. The director wait in `coast_spawn_init_delay` now finds him via
  `level.zombie_director` and gives up after 20 s.
* **v50** (sound format, tools/decal/ranking material fixes, plank-aligned boards, George): audit ok
  -- script link 0/0 incl. George's script, loaded bank all PCM, 1,074 materials ordered/complete,
  `actor_zombie_director_romero` ships at `boss_zombie_spawner`. Installed 2026-09-25 02:10 (ff
  `2c7c48a1...`, 65 images, all three banks; backup `*.bak-pre-v50-20260925-021052`); dist rebuilt
  (934 tests). v47/v48/v49(partial) projects -> G:\codport_archive. Not verified in game.
* **Not ported (non-fatal, seen in the v44 log):** 13 zombie traversal animscripts
  (`maps/mp/animscripts/traverse/zombie_*`; the game links a stub, zombies do not traverse there;
  Black Ops II keeps `zm_jump_*` traversals map-local, e.g. zm_nuked); Black Ops' weapons
  (`Could not load weapon ...`).
* **Disk**: C: filled up during the v43 build. Older Coast projects (v33, v34, v38-v41) and the
  failed v43 were moved (not deleted) to `G:\codport_archive`.

## 3bi. v50 in-game report -> v51 (2026-09-25)

User report on v50: boards wrong, box texture "moving", icebergs mistextured, glowing blue boxes
in windows, no freeze in the water, perks walk-through, far things vanish, guns and zombies silent,
debris lifeboat untextured, George's own animations missing.

* **"Glowing blue boxes" = shadowcaster brushes drawn.** The cyan is `shadow.iwi` (mean 24/196/174),
  the editor texture of `wc/shadowcaster`: invisible light blockers in window openings and wall
  holes. Black Ops flags its 49 such surfaces 0x09 (NO_DRAW | CASTS_SUN_SHADOW, lightmap 31), exactly
  as stock mp_nuketown_2020 does (0x19); the fork derived flags from the material only, so they
  drew. Same loss: CASTS_SUN_SHADOW on 94% of source triangles, 0% in the port. Fixed: world
  groups split by the source bits (world_geometry.CARRIED_SURFACE_FLAGS = 0x0B), node extra
  `codport_surface_flags`, fork `GfxWorldLinker` ORs them in (NO_DRAW -> lightmap 31). Audit
  `check_surface_flags` (blocks v50: 631 no-draw triangles drawn, sun share 0 vs 0.943).
  Ruled out on the way (measured): glass alpha/NaN, reflection probes, primary-light scale,
  exposure, LUT, grid colours, vertex colour, lightmap alpha.
* **Technique-set matcher.** (1) `classify_blend` compared against D3D spellings no dump uses; with
  OAT's (`srcalpha`/`invsrcalpha`) every blend-with-alpha-test read as alpha-test -- in the source
  (1,266 materials) and in the stock profiles (2,290) -- so ice/snow blend layers drew opaque over
  the icebergs. (2) `sw4_3d_*` Shader Workshop sets (sonar, thermal, busdriver, char_skin, cornea)
  won ties: box = char_skin + thermal glow ("moving"), Deadshot sign = sonar, hair = cornea. Now
  only for the same SW4 shader (`sw4_compatible`); `flag`/`treecanopy`/`objective` likewise
  (`behaviour_compatible`). (3) Profiles scored what stock materials *bind*, not what the shader
  samples (`sampled_semantics` from the techset's own args). (4) `zombie`/`head`/`body` no longer
  class a material as character (`mtl_c_` / `c_` do). DB format v3 (`DATABASE_VERSION`), rebuilt.
* **Draw distance.** Dropped LODs (skeleton mismatch / vertex limit) left LOD 0's distance as the
  cull distance: 160 models, zombies culled at 300 (source 6,000-10,000), ship windows at 500
  (4,000). `models.extend_lod_ranges`; audit `check_model_draw_distance`.
* **Perks walk-through.** Their collision had been removed (2026-09-18) because a solid machine hid
  its own use trigger. Now kept as CONTENTS_PLAYERCLIP only (0x10000): players stop, traces pass.
* **Silent guns/zombies.** Donor weapons, notetracks and `_zm_audio` play zm_nuked aliases: 229 of
  239 weapon aliases and all 12 `zmb_vocals_zombie_*` were undefined. `bo2/donor_sounds.py` dumps
  zm_nuked's banks (`--search-path <game>/sound`) and merges every alias the port lacks (2,953);
  audio held by the always-loaded `cmn_root`/`zmb_common` banks (1,237 files) stays there: rows keep
  the stock `...pc.snd` name (hash = stock entry id) and the fork Linker skips data for them
  (`IsExternalSoundAsset`).
* **Frost.** Black Ops II has no frost filter shader anywhere (surveyed all zm zones + mp_frostbite).
  `convert/frost_overlay.py` bakes Black Ops' coverage (`sw4_2d_frost`: m = sat(5(2o+A-1))^4) from
  `frost_test` at 8 opacities; the water script shows them on a full-screen hud element with the
  client script's timing (map patch, `_COAST_FROST`). Refraction not reproduced.
* **Other:** `BOARD_CENTRE` from the repair animations' rest pose; debris lifeboat slot layout
  (`SOURCE_SLOT_LAYOUTS`, and a shadowed-variable crash it introduced, fixed with a test).
* **v51** (all of the above): convert ok, audit ok -- 0 blocking; surface_flags 631/631 no-draw
  triangles, sun share 0.943/0.943; 0 of 368 models culled early; script link exact; loaded bank PCM;
  1,082 material tables ordered. Warning (same as v50, by design): 0 of 2,870 static props collide
  for players (Black Ops zombies props are bullet-only). ff `8817a3a5...`. Not installed: the game
  (plutonium-bootstrapper t6zm, since 02:15) was running.
* **George's own animations (v52).** T5 and T6 `XAnimParts` differ only in one flag (bStreamable /
  bDelta3D) and the delta rotation: T5's 2-component `XQuat` is T6's `quat2`. New fork dumper
  `ObjWriting/Game/T5/XAnim/XAnimDumperT5` writes T6's `.cpxa` (premake regenerated, Unlinker
  rebuilt): zombie_coast.ff -> 224 animations, all 46 `ai_zombie_boss_*`, none streamed.
  `bo2/boss_tree.py` builds `zm_coast_boss.asd/.atr` from stock `zm_nuked_basic`: move/attack/idle/
  taunt/rise/death states re-pointed at his animations with each state's entry count kept (scripts
  index entries), plus set-piece states (`zm_boss_enrage`, `_groundhit`, `_submerge`, `_emerge`,
  `_stumble`, ...). His aitype runs on it and sets `self.codport_boss_tree`; his script plays set
  pieces with `animscripted(origin, angles, state)` + `zm_shared::donotetracks("boss_anim")`, as stock
  `_zm_spawner` does for `zm_taunt`/`zm_rise`. Not yet verified that T6 plays T5-origin data correctly.

## 3bj. The missing behaviour, v53 -> v54 (2026-09-25)

* **Black Ops library functions carried** (`gsc/source_library.py`, translator `_carry`). The
  allow-listed helper scripts are dumped once from Black Ops' `zone/common/*.ff` rawfiles; a call Black
  Ops II cannot resolve is carried as `codport_<name>` when its definition translates with nothing
  removed (no animation, no animtree, no dropped call), recursively. v53: 16 carried (`array_add`,
  `array_remove`, `flag_wait_all`, `set_splitscreen_fog`, ...), unresolved externals 129 -> 104.
  Two bugs found by v53: (1) a carry nested in a carry added its include one level down only, and the
  createart script's `get_players` was an unresolved external -- the post-compile link check blocked
  the build as designed; includes now propagate (`result.includes_added`). (2) A namespaced call was
  carried by name from any script: `mptype\player_t5_zm_coast::precache()` became
  `maps/_utility::precache( model )` (spawns at `get_players()[0]` during precache); namespaced calls
  now carry only from their own script. Both have regression tests that fail on the old code.
* **Traversals** (`bo2/traversals.py`). The 60 negotiation nodes name 13 Black Ops traversal scripts
  Black Ops II lacks. Each is read by the kind of zombie its functions play (`_zombie`, `_crawler`,
  `_director`), gets aliases on `zm_traverse`/`zm_traverse_crawl` (numbered variants where the source
  picked at random; a crawler without its own takes the nearest-height crawl jump), and a Black Ops
  II script `dosimpletraverse( alias )` under the source's name. Tree `zm_coast_basic`; George's own
  11 traversal animations override his aliases. v53: 13/13, 18 aliases.
* **Source animtrees carried** (`bo2/carried_animtrees.py`). `fxanim_props_dlc3` (crane hook,
  lifeboats) and `zombie_coast` (flinger flail, zipline ride on the fake player body) ship as
  `animtrees/*.atr` cut to the animations the zone carries (2 of fxanim's 31). The gates became
  positional (`#using_animtree` governs the functions after it) and `Script.render` keeps each
  declaration before its functions -- hoisted, the last tree would govern a script that declares two
  (zombie_coast.gsc: generic_human at 288, fxanim_props_dlc3 at 1331). gsc-tool compiles both.
  `generic_human` (AI) is not carried: Black Ops II AI plays state-machine states.
* **Sounds from Black Ops' shared bank.** `zmb_box_move`, `zmb_switch_flip`, `zmb_turn_on`,
  `zmb_zombie_spawn`, meteor, lightning, monkey song... live in `zmb_common` (common_zombie.ff), not
  the map's bank. `source_audio.ensure_common_sound` dumps it (cache under local app data -- a dump at
  the scratchpad's depth lost 42 files to MAX_PATH); every string literal in the map's scripts that
  names a shared alias (plus secondaries) joins the map's bank. Aliases no Black Ops bank defines
  (`door_deny`, `door_slide_open`, `lightning_l`, `zmb_bolt`, ...) were silent in the original and are
  no longer fuzzy-substituted (they had become a helicopter door, a menu slide, an A-10 loop):
  `SND_SILENT_IN_SOURCE`. Client `playsound( 0, "alias", ... )` aliases are now read at argument 2.
* **Sun flashes** (`gsc/client_sun.py`). SetSunLight/ResetSunLight (25 calls: power-on flicker,
  lightning) -> `r_lightTweakSunLight`, scaled by the colour over the source `suncolor` mean (.611),
  as zm_tomb's `_lightning_thread` does.
* **Water slowdown** (`gsc/run_anim.py`). `set_run_anim( "walk" + n )` -> the `zm_move_<speed>`
  state through zm_run's `setanimstatefromspeed` hook; `zombie_move_speed` untouched, as in Black Ops.
* **Entity lookups** are checked by the key they use and against source and port separately: the 15
  "missing targetnames" were 4 present under script_noteworthy/classname and 11 the source never had
  (dead code in Black Ops too -- the crane hook and lifeboats are animated by the client's `fxanim`
  targetname loop, not by the server lookup that names their models) -> `SCR_LOOKUP_NOT_IN_SOURCE`.
* **v54** (all of the above): no blocking findings, audit ok, unresolved externals 104 -> 66. ff
  `e248b874...` installed 11:27 with the game closed (hash checked); the user started the game at 11:52.
* **Shared-zone effects** (`convert/shared_fx.py`, before ingest). Each effect the scripts load (and
  each child of the map's own) that the dump lacks is found in the shared zones Black Ops loads for
  zombies (`common_zombie_patch, patch, common_zombie, common, code_post_gfx` -- `common` because
  `maps/_load.gsc` is only there) via `Unlinker --list`, and its package, materials, technique sets
  and models are copied in from a cached `--include-assets fx,material,xmodel,techniqueset` dump
  (13 s). One Black Ops II already loads (zombie eye, blood) is left to Black Ops II. Effects in no
  zone the source loads never played in the original and get no fuzzy stand-in (`FX_ABSENT_IN_SOURCE`):
  `env/weather/fx_lightning_flash_single` (Zombietron's zone only) had become a first-person rifle
  muzzle flash. v55: box flare, neck-shot gib, dog explosion, shell ejects ported; 0 approximate
  substitutions left; audit ok, ff `c1110fd0...`; not installed (game running).
* **Strings** match case-insensitively, as the engine does (`ZOMBIE_WEAPON_BERETTA93r` is en_patch_zm's
  `...93R`). The other undefined keys are Treyarch's own box-only weapon hints; none is a wall buy.
* **AI animations as states** (`bo2/ai_states.py`). In functions governed by `generic_human`, an
  animation the zone carries renders as the state `codport_<anim>` (`AnimRef.state`) instead of
  `undefined`; `animscripted( notify, o, a, anim, ... )` -> `codport_animscripted( notify, o, a, state )`
  (animscripted + notetracks relayed on the caller's notify, so `waittillmatch( notify, "end" )`
  returns); `SetFlagged*( notify, anim, ... )` -> `codport_animflagged`; script-function arguments keep
  their states; other builtins touching the tree are removed as before. States are appended to
  `zm_coast_basic` (and so the boss tree): death animations `notify death_anim` (what `zm_death` waits
  on, and it plays `self.deathanim` as a state), the rest `notify codport_anim`. `set_run_anim( name )`
  plays `level.scr_anim[ animname ][ name ]` when that is a state (the cave slide). Covers the cave
  slide and its deaths, the egg-quest dancers, George's cave slide, zipline, emerge and submerge.
  Real scripts translate and compile with gsc-tool; runtime unverified.
* **v56** (all of the above): no blocking findings, audit ok, ff `9ec93522...`; 14 AI animations as
  states on zm_coast_basic and zm_coast_boss, 0 calls lost to generic_human (was 5), unresolved
  externals 65. Not installed: the game has been running since 11:52 (the user testing v54).
  codport.exe rebuilt (992 tests, smoke test ok). v51-v55 projects archived to G:\codport_archive.
* **v54 in game: map failed to load.** `BG_AnimStateDef_Parse: state 'zm_idle' has subState with anim
  'ai_zombie_boss_idle_a_coast' that was not found in its animtree ... (file zm_coast_boss, line 47)`.
  Black Ops II builds a script animtree from the animations compiled scripts reference with `%`
  under `#using_animtree`, not from the `.atr`; stock zm_nuked's aitype `reference_anims_from_animtree()`
  lists exactly its tree's 272 leaves (the stock client aitype lists none). codport gave every aitype
  the stock 272, so George's 41 animations, the traversal animations and the AI states were in no
  runtime tree (90 across zm_coast_basic and zm_coast_boss; v52-v56 all affected). Fixed:
  `zombies_ai.tree_references` writes one reference per leaf of the tree the aitype runs on. Gate:
  `output_audit.check_animstatedefs` parses every shipped state machine a script's tree declares and
  blocks on an animation no script references under that tree (it reproduces the in-game message on
  v56: `zm_idle: ai_zombie_boss_idle_a_coast`), and on a reference outside a shipped `.atr`.
* **v57 in game** (installed 18:57, ff `81d4a72f...`): past the state-machine parse, then
  `Server script compile error: duplicate animation 'ai_zombie_boss_emerge_from_water'`. The map tree
  now carries George's set pieces as AI states, and `build_boss_tree` appended his animations to it
  again: 4 listed twice in zm_coast_boss.atr. Fixed (`traversals.add_to_tree`, case-insensitive, used by
  the boss tree too); gate: `check_animstatedefs` reports `duplicate_animations` for every shipped
  `.atr` and blocks. Same console: `Could not load scriptparsetree
  "maps/mp/animscripts/traverse/zombie_jump_up_to_climb_reverse_co.gsc"` -- the game truncates the
  traversal script path to 63 characters (29 + 34 of the name) before adding `.gsc`, so the 37-character
  animscript linked a stub. Fixed: scripts are written at `traversals.traversal_script_path` (the
  truncated path; a collision is reported); gate: `check_traversal_scripts` reads every node
  animscript from `BSP/map_pathdata.bin` and blocks when the truncated path is neither shipped nor stock.
* **v58 in game** (installed, ff `56427c9c...`): every server script linked; the client then failed:
  `Client Script uses anim 'pb_zombie_zipline_loop' from tree 'zombie_coast' that doesn't exist on the
  server`. A client tree must be a subset of the server's, and the server's is built from server `%`
  references: the zipline's client script travelled, its server half (`_zombiemode_player_zipline`) is
  replaced by codport's zipline rebuild, so only the flinger's 2 animations were on the server.
  Fixed: `pipeline._reference_client_animations` appends, to the map's main server script under its own
  `#using_animtree`, a reference to every animation a client script uses from a tree the port ships.
  Gate: `client_animations_missing_on_server` in `check_animstatedefs` (reproduces the 3 zipline
  animations on v58).
* **"Too many sound entries, reduce them!" x2692** (every load since v54; 0 in the v50 loads). It is
  Plutonium's message (`plutonium-bootstrapper-win32.exe`, string at 0x4354048 in the dump) on the game's
  own overflow branch in the loaded-bank table build (t6zm.exe 0x4c3a4d: `offset + size > capacity`,
  where the original code skipped the copy). The loop (0x4c3940..) walks a bank's loaded aliases,
  looks each asset id up across all 32 loaded asset banks (0x60f390) and appends the entry to *this*
  bank's table, capped at this bank's own `.sabl` entries/bytes. Aliases playing audio the always-loaded
  banks hold (the donor merge's `.pc.snd` rows) are found in cmn_root/zmb_common and overflow our
  table. Stock zmb_nuked_real.all has the same shape (1,282 loaded files, 1,237 in the common banks,
  `.sabl` of 44 entries), so this is expected noise, not a lost sound: the audio stays resident in the
  common banks, where playback finds it. Unverified: whether stock Nuketown prints it too.
* **Not done, measured:** the 14 `fire_flicker` lights are in the world's 92 primary lights and shine;
  only their scripted flicker is missing (Black Ops II's client `_lights` needs each light's `pl`
  index and a flicker type). Coast has no compass map in Black Ops either.

## 3bk. v59 -> v62: the brush crash, the zipline jump, the exe's own builtins, the globe (2026-09-25/26)

* **v59 in game: crash** at t6zm 0x6b836b in `gjk_brush_t` (vtable 0xbfee78). Its support function
  reads the first corner before checking the count, so a collision brush with 0 corners crashes the
  first time anything sweeps against it. T6 BRUSH `<3f i 3f I i 6i 6i I i 4x>`, numverts at field 21.
  Fixed: `brushes.brush_vertices` (every triple of planes intersected, kept when inside all
  half-spaces, eps 0.05) fills in the corners of any brush whose source had none or a bad range
  (Coast: 110 computed, 0 left). Gate: `output_audit.check_brush_corners`, blocking.
* **Sun flashes over 32**: `r_lightTweakSunLight` has domain 0-32 and the scaled lightning value went
  over; clamped with an `if` (`min` is not a client builtin).
* **v60/v61 zipline.** The jump was inferred from vertical speed, polled every 0.05 s, and the forward
  jump off the platform left the trigger before it counted. Black Ops II *has* `jumpbuttonpressed`
  (server method, 0 args, in t6zm.exe's table), so the trigger now uses Black Ops' own rule: the button
  held, or pressed in the last 0.8 s (a watcher per player, attached to players who connected before
  it started too). The hint is `iprintlnbold` (the `iprintln` line only showed with the user's HUD mod).
* **The exe's builtins are authoritative** (`ScriptIndex.exe_builtins`, from
  `exe_builtins.read_builtin_tables`: server 1,433, client 525, developer-only excluded). The index
  used to know only builtins stock scripts happen to call, so a real builtin no stock script uses was
  "unresolved" and removed: comparing v60's removals with the table found `SetWaterDrops` (George's
  water on the screen) -- restored in v61. v61: unresolved externals 65 -> 63.
* **Zombies globe** (`bo2/zm_globe.py`, `registry._add_globe`). The lobby lists `zm/mapstable.csv` and
  `zm/gametypestable.csv` (patch_zm); the registry mod carries copies with a row per installed ported
  zombies map whose script registers a start location (Call of the Dead at -150, 62), their names in
  `mod.str`, and the loading screen as signpost, map-screen blit and
  `loadscreen_<map>_<zclassic|zstandard>_<location|"">`. Built and installed into
  `mods/codport_maps/mod.ff` (backup `mod.ff.bak-pre-globe-*`); not yet seen in game.
* **v61** installed (ff `480d438f...`, audit ok, hash checked); v60 archived to G:.
* **George's collision (v62).** Black Ops II's `zombie_spawn_init` stands every zombie on a 15 x 72
  capsule; George's body is 94 tall and reaches 27 out (his glb bounds), so walls, props and players
  ended up inside him. Black Ops had his `setPhysParams( 15, 0, 72 )` commented out; Black Ops II's own
  boss of his build, the Panzer (`_zm_ai_mechz`, decompiled), stands on `setphysparams( 20, 0, 80 )`
  with `no_gib`, which George now gets after `zombie_spawn_init`. Checked and ruled out:
  `animscripted`'s 5th argument is a mode, `normal` (default) or `deathplant` (t6zm 0x514110, "Illegal
  mode %s for animScripted"), the same `normal` Black Ops used for his set pieces; stock turns an
  actor's player collision off only for ragdoll deaths; he cannot gib (health reset to 2,000,000 on
  every hit, gibbing needs 10% in one hit).
* **Found, not ported:** George runs on codport's summary of Black Ops' 2,945-line
  `_zombiemode_ai_director` (`gsc/director.py`), and the map's `zombie_coast_ai_director` hooks into
  that core (`level.director_*`, `self.zombie_sliding`, ...) are set but never called. What the summary
  lacks: the speed and electric buffs, the V-R11 reaction, the weapon light, the scream, the nuke and
  tesla reactions, the fling, the melee overrides.
* **Debug menu** (`tools/debug_menu/codport_debug.gsc`, installed as a Plutonium loose script in
  `storage/t6/scripts/zm`): crouch+melee opens (the user's `t6_devgui` owns ADS+melee), ADS/fire
  move, use runs, melee closes. Points, god mode, ignore-me, all perks (the map's `zombie_vending`
  triggers), max ammo, next weapon (`level.zombie_weapons` primaries), Pack-a-Punch, power (the map's
  own `use_elec_switch`), open doors (stock devgui's free trigger), kill zombies / end round / skip 5
  (George spared), spawning toggle, go to George / next zipline, print position. Static row text,
  state as colour, so no HUD-string growth. `check_calls.py` resolves every call against t6zm.exe's
  builtins and the stock zm script index (Plutonium fails the load on an unknown function).
* **Vertex colour never reached the game (v64).** OAT's `JsonMeshPrimitivesAttributes` declared
  `COLOR_0` but the NLOHMANN macro did not list it, so the glTF writer never wrote it and the
  loader never read it: every model *and* world vertex linked opaque white (0 of 777 extracted
  models had it). Both games' shaders multiply by it and take blend-layer alpha from it (56 model
  blend-layer surfaces: gore, ice pieces, snow piles, frosty glass). Fixed in the fork (macro,
  GltfWriter writes it); Black Ops' vertex colour is `D3DDECLTYPE_D3DCOLOR` (OpenBLOPS
  `s_streamSourceInfo`, source 1 type 4: B, G, R, A in memory), Black Ops II's `R8G8B8A8_UNORM`
  (t6zm 0xd1f060: per vertex type (slot, offset, format) triples, source 1 format 28), so the T5
  unpack/pack swap R and B. Blend shaders are otherwise the same maths in both games
  (premultiplied colour, `sqrt(alpha)`), and the port already wrote stock's state bits.
* **Layered world materials drawn (v64).** 326 of Coast's 455 world materials are Black Ops'
  generated layered materials (`*10n_11n(wc/rock:wc/snow_blend)`, 15% of the triangles), all
  collapsed to their base layer since the first world port -- the snow, ice and dirt blended over
  rock and floors never drew ("blending looks off on the ground"). Measured in Black Ops'
  `layer_lmap` shaders: layer k = `lrp(colorMap{k}.a * weight, layer, below)`, weights in
  `COLOR0.y` / `COLOR0.z` (bytes 1 / 0), each layer's UVs in the vertex layer data (`vld`, now
  dumped as `gfx_vld.bin`): FLOAT2 (2 layers) or FLOAT4 (3), then a 4-byte normal transform per
  normal-mapped layer after the first (strides 8/12/16/20/24, 326 of 326 measurable surfaces
  agree). Black Ops II's own layered shaders need the world's `vd1` stream, which the world
  compiler stubs (32 bytes); instead each layered surface is its base (untinted) plus a coplanar
  copy per layer with that layer's material, UVs and weight in vertex alpha -- Black Ops II's
  single-layer blend and multiply-decal shaders compute exactly that mix
  (`convert/world_layers.py`). Layers found only inside the generated materials get a standalone
  material from their own textures. Gate: `output_audit.check_world_layers` (v62: 62 of 37,425
  layer triangles drawn, 0 coloured vertices -> blocks). Fork patch refreshed:
  `tools/oat-world/codport-oat-fork-complete-20260926.patch`.
* **v64 in game (2026-09-26).** Debug menu works. Still "full black props" on the cliffs by the
  lighthouse: flat black cards. They are `mc/mtl_p_dec_ice_cliffs` (on `p_dsc_ice_cliffs02_iceles`)
  and `mc/rus_dec_snow_grunge3`, lit blends in Black Ops (`mc_l_sm_b0c0d0n0s0`, `mc_l_sm_b0c0n0s0`)
  that the matcher gave `mc_projecteddecal` -- a set that projects onto the depth behind it, so
  the card itself drew black. With that refused the next pick was `mc_unlitdecalblend` (unlit,
  would glow at night). Fixed in `techsets.behaviour_compatible`: a projected-decal set only for a
  projected-decal source, and lit stays lit / unlit stays unlit (`lighting_of`); of the v64 map's
  652 sourced materials only those two change. Gate: `output_audit.check_material_behaviour`
  (blocks v64 on exactly those two). Also "he's stuck swinging and can't move": George on v62's
  Panzer capsule (20 x 80). Reverted to the zombie 15 x 72 Black Ops used; `no_gib` kept. v65.
* **Overnight 2026-09-26 (stopped at usage limit).** Done: Quick Revive collision (`getentarray` +
  script_model pick; its target also names clip brush `*108`, getent errored and ended the loop);
  BO1 weapon dumper in the fork (`Game/T5/Weapon/WeaponDumperT5` + generated
  `WeaponConvertT5ToT6.cpp` from `tools/oat-gen/gen_weapon_t5_to_t6.py`: 507 members by name, enums
  by enumerator name with explicit values, damage onto 6 steps; ammo clip-relative flag carried);
  `codport/bo2/weapon_fields.py` (generated); `codport/convert/t5_weapons.py` (dump
  common_zombie with search paths, merge included weapons + upgrades/alt/dual-wield + assets,
  BO1 `add_zombie_weapon` rows, common weapon scripts); pipeline `_merge_t5_weapons`,
  `_graph_t5_weapon_dependencies`, `_emit_t5_weapons` (blanks unconverted refs, hand model),
  weapon fx/sounds wanted; adapter registers BO1 rows (`source_rows`), no zm_nuked-only guns;
  `ScriptDomain.WEAPON_LOGIC` translates `_zombiemode_weap_*`; crossbow script init after `_zm::init`.
  Unlinker installed (`71D65C79...`). Tests added (test_t5_weapons). Barriers measured: all 32
  ZBarriers face the wall normal and sit on BO1's plank centre within 2 units -- need a screenshot.
  NOT done: v66 conversion was mid-run (models stage) with guns only (started before the
  weapon-script/sickle changes); not audited, not installed. Next: finish/redo as v67 with
  everything, full test run, audit (link errors from weapon files are the main risk), install.
  G: is full (0 bytes): v62/v64 archive moves stopped partway, split across C: and G:.
* **v66 (BO1 guns, first build).** Converted and linked (50.6 MB) but 19 BO1 view models were
  refused: `MDL_NO_USABLE_LOD`, 40 weapons' `gunModel` blanked (invisible in hand). Cause: OAT
  writes one vertex buffer per model that every surface's POSITION accessor points at; `GlbStats`
  and `Lod.vertex_count` summed per surface (AK-74u: 28 x 10,934 = 306,152 > 65,535). Fixed: both
  count each buffer once (`PrimitiveStats.position_accessor`, `SurfaceInfo.vertex_buffer`); tests
  `test_glb_shared_vertices`. Gate: `output_audit.check_weapon_files` (a shipped primary with no view
  model, or a model/animation a weapon names that the project does not ship, blocks; v66: 34).
  v67 re-run into the v66 folder (C: had 1.5 GB free, G: none).
* **v67 blocked (8).** (1) Seven view models over 32 surfaces per LOD (AUG 41, Commando 45, FAL
  42, FAMAS 38, Galil 44, M14 41, M16 39): Black Ops splits one material across surfaces. Fixed:
  `glb.merge_primitives_by_material` (one vertex buffer, one mesh+node per surface in OAT glbs:
  concatenate each group's indices into its first mesh, detach the rest from their nodes -- the
  loader reads only node meshes), run in `_stage_mesh` when the source LOD is over the limit;
  `ConvertedModel.merged_surfaces` lets `LIMIT_MODEL` accept the shipped count. Commando 45 -> 26.
  (2) `self CalcWeaponOptions( cammo )` in the nesting dolls: Black Ops II needs 2..5 args ->
  `signatures.adapt` adds lens 0. v68 re-run in the same folder (C: 1.1 GB free).
* **v68 built (81 BO1 weapons, 7 view models merged, weapon scripts translated), audit blocked (2).**
  `mc/mtl_fx_shell_alpha` / `mc/mtl_fx_shotgun_shell_alpha`: lit blends in Black Ops, and Black Ops
  II ships both under the same names with `mc_sw4_3d_viewmodel_transparent` (MAT_STOCK_MATCH). The
  gate, not the port, was wrong: `check_material_behaviour` now takes Black Ops II's own answer for a
  material it ships (`stock_materials` from the learned database). Not installed; v69 instead.
* **v69 (whole classes found while v68 audited).**
  (1) **Patch zones.** `common_zombie_patch.ff` loads after `common_zombie.ff` and replaces its
  files; the weapon merge read only the base, so the crossbow, monkey, freeze gun and Wunderwaffe
  scripts, the powerups script and the weapon table (`add_zombie_weapon` rows: sticky grenade, the
  sickle's vox) were the unpatched ones. `COMMON_ZONES` is now patch-first; `first_found` picks the
  copy the game runs; `_refresh_merged` replaces an earlier run's copy of a file that no longer
  wins. (The map's own zone was already overlaid with `zombie_coast_patch`: all 11 scripts and 7
  weapons identical.)
  (2) **Weapons the map gives by script.** Call of the Dead never includes the Wunderwaffe or the
  Death Machine (George's powerups give them) but precaches both; `weapons_given_by_map_scripts`
  (`PreCacheItem` / `GiveWeapon` literals) adds `tesla_gun_zm`, `minigun_zm` -- the names Black Ops
  II's `_zm_powerups` gives (t6 decompiled) -- and with the tesla, its patched script.
  (3) **The Wunderwaffe's arc.** Black Ops' `_zombiemode_spawner::zombie_damage` called
  `tesla_damage_init`; Black Ops II's `_zm_spawner` has no Wunderwaffe but has
  `register_zombie_damage_callback` (same 5 arguments, t6 `check_zombie_damage_callbacks`).
  `zombies_adapter.SPAWNER_DAMAGE_HOOKS` registers a generated `codport__zombiemode_weap_tesla_damage`.
  (4) **George's drop** is now Black Ops' `director_calmed`: `tesla` if the egg was done before
  (`coast_director_should_drop_special_powerup`), else `minigun`, plus `free_perk` (was free perk +
  max ammo).
  (5) **Powerup models.** Black Ops II's `_zm_powerups` precaches each included powerup's model by
  name (`zombie_bomb`, `zombie_skull`, `zombie_ammocan`, `zombie_x2_icon`, `zombie_carpenter`,
  `zombie_firesale`, `zombie_pickup_minigun`, `zombie_pickup_perk_bottle`) and no zone a usermap
  loads has them; v68 shipped none (every drop the default model). `bo2/zombies_powerups.py` + graph
  roots (`_graph_powerup_models`); gate `output_audit.check_powerup_models` (v68: 8 missing).
  (6) **Moved functions.** `_zombiemode_spawner::find_flesh` is `_zm_ai_basic::find_flesh` in Black
  Ops II and `set_zombie_run_cycle` is `_zm_utility`'s; both were removed, so a zombie that came down
  the cave slide never restarted its hunt. `GscTranslator._redirect_moved`: the library survives,
  exactly one sibling script exports the name, and it accepts the arguments (SCR_CALL_MOVED).
  (7) Black Ops' `bbPrint( "table: format", ... )` telemetry removed (Black Ops II splits table and
  format; the sickle's read `level.team_pool`, never set, after taking the points).
  Fork patch refreshed: `tools/oat-world/codport-oat-fork-complete-20260926b.patch` (74 files, adds
  the weapon dumper).
  v69 built clean (57.8 MB): 84 weapons (+ `tesla_gun_zm`, `tesla_gun_upgraded_zm`, `minigun_zm`),
  8/8 powerup models, 3 calls moved (incl. `animscripts\utility::GetYawToSpot` -> `zm_utility`),
  61 unresolved (was 64), the tesla script translated with none. Not audited: v70 instead.
* **v70.** (1) Black Ops' `_anim::anim_loop` (the crane hook and lifeboats, removed since the first
  port) -> `codport_anim_loop`, `setanim` per cycle (server has no `setanimrestart`; `clearanim` +
  `setanim` at blend 0) (`gsc/anim_loop.py`). (2) `assertex` / `assert` / `assertmsg` removed as debug
  checks (`signatures`), not counted unresolved or developer-only, so the helpers around them carry:
  `_utility::disable_pain` (lighthouse egg) opens with an assertex. (3) The Wunderwaffe picks each
  death from `level._zombie_tesla_death[ "zombie" ]`, set by Black Ops' `_zombiemode::init_anims`,
  which Black Ops II never sets: those lines open the tesla script's `init()` before translation
  (`t5_weapons.ZOMBIEMODE_SETUP`). (4) Black Ops II's `_zm::init_fx` loads the Wunderwaffe's head-kill
  effect from Black Ops' own path (`maps/zombie/fx_zombie_tesla_neck_spurt`), which no usermap zone
  has; carried with the weapon (`t5_weapons.STOCK_SCRIPT_EFFECTS`). Surveyed every literal
  `precachemodel` / `loadfx` in the 147 decompiled t6 zombie scripts against common_zm + patch_zm +
  the port: the rest missing are for features Coast does not have (dogs, monkeys, window bars, red
  powerups, turbine, other maps' perks). v70 exited 3 (SCR_SYNTAX_INVALID): the setup was matched by
  script stem and also went into `clientscripts/_zombiemode_weap_tesla.csc`, which has no animtree;
  now server `.gsc` only (test added). **v71 built (exit 0, 57.8 MB), audit ok, INSTALLED
  2026-09-26 07:19** (sha256 `659043714a9a...`; `zmb_coast.all.sabl` changed and verified, the other
  banks identical; 2,488 images; backup `zombie_coast.ff.bak-pre-v71-20260926-071947`). Audit: 84
  weapons all drawn, 9 powerups with models, 863 materials behave, 32 window + 6 box ZBarriers,
  layers 37,457 / 37,425, sun-shadow share 0.921 / 0.921. 58 unresolved calls (v68: 64).
  `codport.exe` rebuilt (tests pass, doctor ok). C: 582 MB free. Checked and not a bug: Black Ops' window `clip` brush is monster
  clip only (contents 0x20000), so Black Ops II's `blocker_init` deleting it does not let players out.
* **v71 in game (user + a friend's package, 2026-09-26) -> v72.** Reported: most sounds missing,
  reverb, guns/reload silent; white-square reticle; checkerboard powerup icon; box with the "missing
  box" in it, unhittable at angles, MISSING_ACTIVATE_TRIGGER_TEXT, no lid/jingle; zombies idle behind
  barriers; boards "wrong rotation"; frozen but can still move; V-R11 turns George human, he sinks
  through the floor; lighthouse light; ziplines; scopes crash; crash (last gsc error in
  playerhealthregen / donotetracks, 0xC0000005 at 0x74ea83 in anim code).
  (1) **Sounds.** console_zm.log: "Too many sound entries, reduce them!" x 2,504 (x 2,692 in every
  earlier session). Plutonium's hook on t6zm.exe 0x4c3a4d: loading a bank copies every loaded asset
  its aliases name into the bank's own buffer (`loadedAssets`, entry count / dataSize at +0x1270 /
  +0x1278), and the Linker declared only the audio it wrote -- 8,825 donor rows named cmn_root /
  zmb_common assets (1,124, 120 MB) uncounted. Now written into the port's bank
  (`donor_sounds.stock_loaded_audio` / `stock_wav`); donor `wpn_*` for guns not shipped and `*nuked*`
  aliases left out; the donor's guns not built beside the source's (`kept_beside_source_arsenal`).
  Gate `check_loaded_sound_budget` (v71: 8,833 rows). Reverb: Black Ops sends median 94 vs stock 40,
  scaled 40/94 (`source_audio.REVERB_SEND_SCALE`; by ear).
  (2) **White reticle / HUD / scope overlays.** Black Ops types a 2D texture `2D`; read as unknown the
  binding was skipped and `$white` filled the slot. The slot name now decides (`plugins/oat.py`).
  (3) **Powerup HUD icons**: `_zm_powerups` precaches five; common_zm has only insta-kill with an
  image. Carried from Black Ops (`zombies_powerups.POWERUP_HUD_MATERIALS`, gate).
  (4) **Box**: Black Ops' `<chest>_rubble` bear pile and hint-less chest trigger removed (Black Ops II
  never hides rubble; the trigger took the use key). Lid: to be seen with the pile gone.
  (5) **Barriers**: stock zm_transit (38): the ZBarrier stands on the window's negotiation node on the
  ground, goal 3 behind / 4 below, struct 44 ahead; Black Ops' goal/struct layout is the same. v51-v71
  stood it 26-33 up in the window (a misread of the repair animation's quantised tracks), so attack
  spots and climb animations started mid-air. Now: tags' mean across the planks, 4 above the goal,
  yaw only. Gate `check_barrier_ground` (v71: 31 of 32).
  (6) **Start-up events**: Black Ops II has no `all_players_connected` / `all_players_spawned` /
  `fade_in_complete` / `fade_introblack` / `first_player_ready`; the freeze, distance tracking, eggs,
  flinger and blizzard cycle waited for good. `signatures.LIFECYCLE_FLAGS` -> `initial_players_connected`
  / `initial_blackscreen_passed`; gate `check_script_flag_waits` (stock flags in `bo2/stock_flags.py`,
  zone flags from `add_adjacent_zone`, entity values).
  (7) **George**: V-R11 calms him (Black Ops' `director_humangun_hit_response`); submerges only at the
  water; sends `audio_begin_director_vox` / `director_submerging_audio` / `quiet_on_the_set_achieved`.
  Not the port: "electricity and red vision on reload" is Electric Cherry, which Coast does not have
  (the user's `unlimitedperks` / Dex mods were loaded).
* **v72 in game -> v73: "plutonium crashed" -- every prop linked skinned.** Dump
  `plutonium-r5346-t6zm-2026-09-26_07-02-39`: AV in the `rep movsb` of a memcpy (Plutonium's
  module) called from t6zm 0x77c736, chain 0x7422b7 -> 0x7418f4 -> 0x77e695 -> 0x77e2e6. Read from
  the executable: 0x7417e0 is the static-model tess, and surfType 4 (the name table at 0x1039220:
  `R_TessStaticModelSkinnedDrawSurfList`) sends a surface to 0x77e5c0/0x77e260, which maps (D3D11
  `Map`, vtable +0x38) a fixed 20 MB dynamic vertex buffer (t6zm 0x74b480: two of 0x1400000 bytes,
  32-byte vertices, 655,360 per frame; separate from the map's `skinnedverts` asset, which sizes the
  other pair at 0x74b3e0) and copies the surface's `verts0` in. The over-full check pushes 0x25 to
  0xa30d90, which is `ret`: the copy writes past the buffer. At the crash the cache was at 0x1923320
  (26.3 MB) copying a 1,456-vertex / 1,556-triangle surface -- `rus_cargo_palette_snow`, a one-bone
  prop. v71's crash (0x74ea83, null surface after the same cache copy) and the earlier 0x12D9C75E
  memcpy crash fit the same overrun.
  **Cause (whole class):** OpenAssetTools links a surface rigid only when its vertices have *no*
  weights, but every model gets at least a generated root bone (`AutoGenerateArmature`), so every
  vertex has one weight and every surface linked deformed (SKINNED|DEFORMED, blend data). v72's
  4,751 placements over 229 prop models: 2,954,227 vertices through that cache when all in view.
  **Fix (fork, `LoaderXModel`, T6):** one bone per vertex and per triangle -> per-bone rigid vertex
  lists, no blend data, not deformed (what the dumper's `OmitDefaultArmature` recognises as stock).
  Rigid lists need an `XSurfaceCollisionTree`: the model-marks walk (0x4bc1b0, called only from the
  marks code at 0x753876 / 0x753d4a) reads `vertList[i].collisionTree` with no null check. Format
  read from 0x8e3a40 / 0x8e3f70 / 0x8e3ea0: box = (xyz + trans) * scale in u16, query +-0.5;
  `childCount >= 0x8000` = leaf node with `childCount - 0x8000` leaves from `childBeginIndex`; a leaf
  is one surface-absolute triangle (two from `value - 0x8000` when >= 0x8000); node ranges go
  through a 64-slot ring and the walk gives up at 63 pending. Built as root -> <= 62 clusters ->
  leaf nodes of 16 triangles in median-split order, scale into 65533 with a unit of slack. Also:
  the rigid-tri sort comparator returned `true` for two equal elements (not a strict weak order)
  and `HasAnySkinnedSurfs` added `surfIndex` twice. Verified: a test zone (pallet, stairs, AK-74u
  view model, zombie body) round-trips through the Unlinker with identical triangles and bones, the
  props dumping without a skin (v72's dumped with one); 31 trees dumped from the linker checked
  against a replica of the walk: every triangle once, every box holds its triangles, 0 misses over
  200 random mark boxes each, at most 62 pending. Linker `A409B3C4...` (was `58B90159...`, kept as
  `Linker.exe.bak-pre-rigid-*`), patch `codport-oat-fork-complete-20260926c.patch`.
  **Gate:** `output_audit.check_static_models_rigid` -- each placed model judged by the linker's rule
  (`glb.rigid_and_skinned_vertices`), and one-bone props must dump back from the built fastfile
  without a skin (the audit now also dumps `xmodel`); budget 65,536 skinned vertices over placements.
  On v72: 229 of 229 shipped skinned, 2,954,227 vertices -> blocked. `worldpkg.read_static_models`
  reads the first 108 bytes of Black Ops II's 140-byte records (it raised on them).
  **v73 built (exit 0, 52.9 MB; v72 57.8 MB), audit ok, INSTALLED 2026-09-26 20:46** (sha256
  `61300066305c...`; only the .ff changed -- banks and all 2,424 images identical; backup
  `zombie_coast.ff.bak-pre-v73-20260926-204654` = v72, pre-v62 backup recycled). Audit: 4,751
  placements over 229 models, all 229 dumped back rigid, 0 skinned vertices. Tests 1,072 passed.
  Friend package `D:\codport_share\ZombieCoast_BO2_Port_v73_Test(.zip)`.
* **George's lamp (for v74, not in v73).** Black Ops' `director_add_weapon` attaches
  `t5_weapon_engineer_club` (which carries `tag_light`) and flips `_ZOMBIE_ACTOR_FLAG_DIRECTOR_LIGHT`;
  the client (`clientscripts\_zombiemode_ai_director::zombie_director_light_update`) steps the lamp
  effect per flip. The port shipped the club and all four lamp effects but never attached the club,
  and the translation removed the callback registration (its library is not in Black Ops II). Now
  `director.py` attaches it and drives the flag (`codport_george_light`: docile / full / damaged /
  blinking, 0.25 s per flip), and `map_patches` re-registers the callback on the map's own copy
  (`GEORGE_CLIENT`); both compile with gsc-tool; `test_george_carries_his_stage_light_and_its_lamp`.
* **v73 in game -> v74.** Reported: nesting dolls crash from the box; akimbo guns broken; most
  gun sounds missing or wrong; music easter egg silent; egg lights and cues missing; some icons
  and scopes drawn wrong; ziplines ("you just fall and lose your gun, no prompt"); George floats;
  Scavenger effect colours. No crash in the skinned cache since v73.
  (1) **Dolls crash** (dump 21:13, AV 0x67bcaf under 0x794780): Black Ops II's
  `calcweaponoptions` (0x820a90) reads exactly two arguments as a multiplayer class and slot and
  looks the camo up in `customClass` stats a zombies game lacks; v67 had padded Black Ops'
  `( camo )` to `( camo, 0 )`. Now `( camo, lens, 0, 0 )`, zombies' own `_zm_weapons` form (3..5
  arguments: camo in 7 bits, the dolls' 16..19 fit). Gate `check_zombies_class_options`.
  (2) **Akimbo**: `t5_weapons.WEAPON_FIELDS` said `dualWieldWeapon`; the weapon file (OAT's T6
  WeaponFields.h) says `DualWieldWeapon`, so no left hand was carried (CZ75 DW and upgraded, Mustang
  & Sally, upgraded HS10 and PM63). `check_weapon_files` now also blocks a weapon naming a weapon
  the project does not ship; a test checks every `*_FIELDS` name against WeaponFields.h.
  (3) **Sound, whole class**: the fork's T5 bank dumper wrote every alias 3d / grp_ambience /
  bus_fx and read group, curve, pan and snapshot indices through Black Ops II's tables. Black
  Ops' 2d sounds carry no distance, so 1,164 alias rows (593 aliases: the player's shots and
  reloads, `mus_egg`, the blizzard, power-on) shipped 3d with range 0 -- inaudible. t5sp.exe keeps
  its own alias field table (0xa63bb0: name, offset, width, shift, enum): flags at 0x14 -- loop 0,
  spatialized 1, real_delay 2, distance_lpf 3, doppler 4, is_big 5, futz 6, pause 7, music 8,
  stop_on_death 9, timescale 10, voice_limit 11, bus 12-13 (world/game/voice), type 14-15, group
  16-21, move_type 22-24, limit 25-26, entity_limit 27-28, randomize 29-31 (flags). Group/curve/
  pan/snapshot names come from Black Ops' SndDriverGlobals (code_post_gfx.ff "singleton"; new
  `SndDriverGlobalsDumperT5`: 36 groups, 24 curves, 25 pans, 61 snapshots). Mapped to Black Ops II
  by the 988 aliases zmb_common and zm_nuked's bank share (PanType 99%, group 89%, duck 91%, limit
  90% agreement after; 84 / 6 / 0 / 0% before); entity limit `reject` -> `oldest` (830 of 893).
  Unlinker `3BA23822...`; `COMMON_SOUND_VERSION` 2; gate `check_inaudible_aliases` (stock zm_nuked
  0 of 10,550; v73 1,182 rows). Patch `codport-oat-fork-complete-20260926d.patch` (76 files).
  (4) **Icons and scopes**: Black Ops' `2d` material ranked by behaviour landed on
  `sw4_2d_anim_icon` for the 37 names Black Ops II lacks (weapon icons, the Scavenger's indicator,
  the Dragunov's scope); Black Ops II draws all 10 scope overlays, all 10 reticles and 380 `hud_`
  materials with `trivial_9z33feqw`, as did the 29 Black Ops `2d` materials matched by name.
  `_choose_techset` step 3b.
  (5) **Ziplines**: Black Ops' "Closed Set" prompt at a shut gate (`ZOMBIE_COAST_ZIPLINE_NO_ACCESS`),
  its client flags during the ride (FOV/rumble for the rider, the hanging body for others), the
  rider hidden, and a 15 s failsafe that hands back weapons and movement if the ride thread dies.
  (6) **George's lamp** (above) and a debug-menu row, "Fire next exploder", to check the egg and
  lighthouse exploders in game (the exploder paths were checked offline: server and client
  createfx register exploders in the same order, the server table is built after the map's
  createfx; nothing found broken).
  Egg references audited statically (entities, models, effects, sounds, exploders): all present
  except two co-op "Drink Up" entities Black Ops' own map lacks too.
  (7) **Effect colours, whole class**: Black Ops keeps `FxElemVisualState::color` blue first
  (D3DCOLOR), Black Ops II red first -- fire/explosion/spark samples 972:139 blue-first in Black
  Ops, 2,681:175 red-first in Black Ops II (zm_nuked); the Scavenger's explosion (0,212,255) read as
  cyan. FxLoaderT6 swaps bytes 0 and 2 of every sample of a T5 package (Linker `5FC215ED...`,
  verified on a test zone: colours swapped exactly, every other byte unchanged). Gate
  `check_fx_colour_order` (the audit now dumps `fx` too). v74 was built with the old Linker and
  re-linked with this one from the recorded link command.
  **v74 audit ok, INSTALLED 2026-09-27 01:49** (sha256 `116c62a5c2ee...`; banks and images
  unchanged -- alias settings live in the fastfile; debug menu updated; backup
  `zombie_coast.ff.bak-pre-v74-20260927-014940`). Audit: 229/229 prop models rigid, effects 977:135
  red-first, 0 of 12,353 alias rows inaudible, 89 weapons complete. Package
  `D:\codport_share\ZombieCoast_BO2_Port_v74_Test(.zip)`.
  **Install-ToPlutonium.ps1** kept 3 backups and `Remove-Item`-ed the rest (a 23:33 run lost
  pre-v64/v65/v71 for good); now keeps 5 and sends older ones to the Recycle Bin.
  **New resources** (2026-09-27): community T6 mod tools (`Downloads\v1.0.0\modtools`: cod9map64,
  arclight64, CoD9Radiant, an OAT-based Linker) and a Ghidra BO2 engine decomp
  (`Downloads\BlackOps2`, addresses not t6zm's).
* **v74 in game -> v77 (2026-09-27).** Reported: ziplines and George "still randomly floating after
  spawning in"; the egg's green light from the sky does not show; some audio still wrong; an electric
  orange filter at 0 ammo; the egg's last step (the V-R11) cannot be done; "start with the tools".
  (1) **Animation calls in Black Ops' shape, whole class.** The translator turned `%anim` literals of
  the AI tree into state names but left calls whose animation came in a *variable* in Black Ops'
  shape: `animscripted( "zombie_react", origin, angles, react_anim, "normal", undefined, 1, 0.4 )`
  (the V-R11, `_zombiemode_weap_humangun`) reads the notify as the origin in Black Ops II and the
  thread ended before `self.animname = "human_zombie"` and the run for the lighthouse -- the egg's
  sacrifice step (`coast_egg_sacrifice_spot_start` waits for a `human_zombie` in
  `trig_human_into_the_light`) could never happen. Same for `getAnimLength( state )` (George's
  surfacing; Black Ops II's takes an xanim only) and the crossbow bolt's taunt outside an AI-tree
  function. Now `codport_animscripted` / `self codport_anim_length( x )` (`getanimlengthfromasd`),
  and any server `animscripted` with more than 5 arguments. Gate `check_animation_call_shapes`
  (v74's audit had only *warned* "animscripted called with 8 arguments").
  (2) **George floating**: `codport_george_rise` played `zm_boss_emerge` from the spawn point; Black
  Ops started it 82 down and 295 back in the sea (`coast_director_water_rise`), so the animation's
  own motion ended it 82 units in the air. It now backs him off by the state's move delta (stock
  zm_move's `getanimendpos`, reversed), drops him to the ground after, and a re-entry stands him at
  the water point (stock `spawn_zombie` ignores its spawn point).
  (3) **Effect element flags, whole class.** The decomp's FxElemDefFlags showed Black Ops II inserted
  a flag at 0x100: collision, die-on-touch, draw-past-fog, draw-with-viewmodel, block-sight and
  item-clip sit one bit higher, thermal two, and Black Ops' 0x4000 (1,336 of 5,082 elements) and
  0x10000 have no counterpart. Paired 1,148 elements of effects both games ship under one name
  (BO1 common/mp/zombie zones vs BO2 common/zm/mp, dumped to D:\codport_fxflags): verbatim 65% match,
  remapped 96%. FxLoaderT6 T5_ELEM_FLAG_BITS (Linker 2E59C2CB...). Gate `check_fx_flag_layout`
  (item-clip share: stock 0.14%, v74 39%, v75 0.2%). Likely the sky beam (exploder 755,
  fx_zmb_coast_beam_vert_shaft, whose line elements read as superflare + item clip).
  (4) **Ducks.** Black Ops' snapshots (per bank `snd_snapshot`, an alias's `duck` applies one while it
  plays) were never carried: every Duck cell cleared. SndBankDumperT5 writes them as Black Ops II
  ducks (Unlinker 62428B42...); Black Ops' snapshot ids equal Black Ops II's SND_HashName of the name
  (11 of 11). The global ones live in code_post_gfx's spl_ui bank (221: plot_dialog, whizby_duck,
  projectile_close, the guns' 3p ducks), now a shared zone (`COMMON_SOUND_VERSION` 3). codport
  resolves names/@ids, weighs each duck group by the shipped aliases' snapshot groups, and lists
  them in the .all bank: 23 ducks, 348 aliases. Gate `check_duck_references`.
  (5) **George's buffs** (not carried before): scream -> two zombies super sprint (round 6+), slam ->
  zombies within 256 electrified (the map client's look), players within 1024 shocked, melee on an
  electrified zombie shocks, its death can drop Max Ammo (`director_max_ammo_watcher`).
  (6) **15 dropped lights**: `white_light` (and gobo_grate/int_grate) ship in our zone through the
  native world's primary lights, but the entity check knew only always-loaded definitions.
  (7) The 0-ammo filter is Electric Cherry from the user's own `unlimitedperks-compiled.gsc` (Call of
  the Dead has no such effect). Tools: All2Raw's stock dumps (195 .duk, alias sheets) and the decomp
  paid off; cod9map64 compiles the zombies template; arclight64 needs All2Raw's materials; a
  cod9map/arclight world would re-bake Coast's lighting without Treyarch's lights (less 1:1).
  BO1 custom maps (mod.ff + .iwd) deferred by the user; `all_iwd_archives` added for later.
  The audit's entity check now also reads the built fastfile's own zone listing (the world linker
  adds gfxlightdefs the zone file does not name). v75 (fb487a83) blocked on the crossbow; v76 checked
  the ducks link. **v77 audit ok, INSTALLED 2026-09-27 07:15** (sha256 `3bf35808f4ab...`; banks and
  images unchanged; backup `zombie_coast.ff.bak-pre-v77-20260927-071537`). Audit: effects item-clip
  0.2%, 0 Black Ops-shaped animation calls, 23 ducks / 348 aliases, entity refs ok; one warning, the
  collision oracle's `0 of 2870 solid props` (the T6 dump writes no clip_smodel_collision.json; the
  model-side check finds 21,808 collision triangles -- an audit gap, not the map). Package
  `D:\codport_share\ZombieCoast_BO2_Port_v77_Test(.zip)` -- v74's zip had lost its README and bug
  template (names with spaces); v77's has both and v74's notes. 50 old audit dumps moved from C: to
  `D:\codport_archive_audit` (C: was at 1.4 GB).
* **v77 -> v78 (same morning).** (1) **Short WMA clips, whole class**: 78 Black Ops clips of one or two
  packets (the Wunder Waffe's switch/sweeps/impact, the Scavenger's L96 bolt, the Ray Gun's raise,
  the sticky grenade) decoded cleanly one sub-frame (512 samples) short at every bit rate, never
  matched the stored frame count, and were left out. `_decode_wma` takes the first clean decode
  within one WMA frame and pads it with silence (the same first rate exact decodes take: 6000 mono
  44.1 kHz, 12000 stereo 48 kHz; 289 of 289 short clips of the dump now decode to length). (2) **Loops
  without a wait, whole class**: `beat_break` (the egg's dancing human) lost its only wait,
  `zombie_shared::wait_anim_length`, when that was removed as unresolvable -- an infinite loop the
  moment the V-R11's human reached the light. `wait_anim_length` -> `self codport_wait_anim_length`
  (state length less blend); any while / `for(;;)` loop whose only wait was a removed call gets
  `wait 0.05;` (`_keep_loops_yielding`); gate `check_loops_yield` (v77: exactly that one loop).
  codport.exe rebuilt (Build.ps1, tests passed) with Linker 2E59C2CB / Unlinker 62428B42.
  (3) The audit's `0 of 2870 solid props collide` warning was the audit's own: a Black Ops zombies
  port makes props bullet-only on purpose (`_bullet_only`, 0x2080; Black Ops never moved players
  against static models); it now counts props with collision of any kind (2,870 of 2,870). Stock
  zm_nuked's props are 0x1 (302 surfaces) -- the port differs by design, matching Black Ops.
  **v78 audit ok, no warnings, INSTALLED 2026-09-27 07:47** (sha256 `1b5a074f1719...`; zmb_coast.all.sabl
  changed, `519ce64c...`, backed up beside it; the other banks and images unchanged; backups
  `*.bak-pre-v78-20260927-074740`; the oldest .ff backup recycled). 78 files decoded, 3,393 aliases.
  Package `D:\codport_share\ZombieCoast_BO2_Port_v78_Test(.zip)` (the unsent v77 package became it;
  its zip recycled). Known gap: Coast's frost screen filter (BO1 `_filter::*_filter_frost`, 10 calls
  removed; Black Ops II's `_filter.csc` has no frost -- needs BO1's generic_filter_frost on a BO2
  filter technique).
* **Open, need the user's eyes:** black patches near the lighthouse base (not a missing image: the
  light-ray effect is additive, the one empty image is unused), "brighter than Black Ops" (exposure,
  grid and grade were carried from both executables, §3bg), ground blending.

## 4. Other measured differences vs stock (not yet root-caused)

* Lightmap: ours 512x2048 streaming=1; stock 512x3072 (and 512x1536), streaming=0.
* Reflection probes: ours 1 with `,$black`; stock nuketown 25 real probes.
* sunParse: stock sunCd.w = 14, exposure 3.0; ours sunCd.w = 1.0, exposure 1.0.
* vertexDataSize1: stock 33,764; ours 32 (stub).
* OAT `Unlinker` crashes (0xC0000409) when `-o` is a very long path; use a short output dir.

## 5. Next actions

Done this session: 1) map-local techsets embedded + runtime reference audit; 2) light-grid
remap + clamp; 3) brush verts, real submodel brushes, plates dropped, source-vs-port collision
oracle; 4) three-page lightmap from BO1's own shader encoding; 5) prop collision via collSurfs;
6) sky brushes back in the tree; 7) shipped-output audit; v21 installed.

Remaining (in order):
1. In-game test of v21 by the user (docs/MANUAL_TEST_CHECKLIST_2026-09-15.md). Anything the
   game reports outranks every offline result above.
2. Reflection probes (`$black` vs stock's real probes), `sunCd.w`/exposure vs stock, and
   `vertexDataSize1` stub — measured differences, not yet root-caused (§4).
3. Visibility: 1 cell / 0 portals.
4. Dynamic entities (1,093 physics props, 16 brush dynEnts) and entity-prop collision.
5. `worldpkg.SMODEL` T6 layout (140 bytes) so T6 packages' gfx smodels can be read.
6. Zombies ports: runtime set now measured; rebuild zombie_coast/zombietron staged and audit.
