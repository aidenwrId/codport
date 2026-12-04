# PC maps → BO2 PC / T6 Plutonium: audit and implementation plan

Audit date: September 13–14, 2026. Scope follows the user's clarification: PC to PC. H1 console conversion is reference material, not the destination pipeline.

## Decision

The project is a useful extraction/conversion framework, not a universal map porter. Its highest-value missing feature is original source-world ingestion. It already drives an experimental T6 world compiler. Replacing that compiler first would not recover missing geometry.

“Any map” requires engine-specific readers, target-budget handling and gameplay adapters. Some source features must be substituted or redesigned. A successful fastfile build cannot establish equivalence, loading, or playability.

## Where prior work stopped

No Git repository or Claude handoff log was found in the supplied project. The referenced conversation contains only the request and README attachment. Attribution to Claude cannot be established from this evidence; the following is the latest observable project state.

- A Python/Qt application with detection, OAT and extracted-dump plugins, CODIR, converters, dependency graph, repair/validation, reports, CLI, GUI, registry and installation support.
- `codport/bo2/native_world.py` and `convert/pipeline.py` implement glTF generation and invoke the bundled world linker. The generator explicitly calls `add_floors(entities)` and places available models. It never imports original GfxWorld surface buffers.
- `tools/oat-world` identifies OAT PR #539, commit `e4fb8b4708f780bb2dccba0792e18fefa57f3be8`, plus an intermission-entity preservation patch. The Linker file hash is `d83e49854c76ffc9afa88de7d4760a0f3ff5f377fed0c864b5b354492f74ca1a`. Documentation identifies source provenance; a binary hash alone does not prove that source built it.
- The linker and patch were last written September 13 around 15:35 local time. The packaged application and successful PyInstaller log were written around 16:02.
- `docs/t6_gap_analysis.md` already recommends a T5 GfxWorld dumper, then collision, lighting and visibility work. It claims Area51 was playable and Coast linked. These are historical assertions, not reproduced runtime results from this audit.
- Only `projects/mp_area51_bo2` is retained here. It contains `project.json`, extracted and normalized data and `reports/analysis.json`. No project `.ff`, fidelity report, completed build report or runtime evidence is retained under this project. Source metadata points outside the project to `Desktop/New folder (2)/mp_area51.ff`.

## Inventory and checks

The accompanying `inventory.json` lists every observed file and size. Snapshot totals: codport 17,794 files / 2,491,573,972 bytes; H1 748 files / 830,139,978 bytes. Counts include caches, binaries and duplicate extracted assets and precede final audit documentation.

| Area | Observed content |
|---|---|
| Application | Python modules under `codport`; no package dependency lock; GUI uses PySide6 |
| Tests | Six original Python test files; 240 tests passed before edits; four regression cases added |
| Build | `Build.ps1`, root and `build_tools` specs, `build`, `dist/codport/codport.exe`, successful historical build log |
| Tools | World Linker/Unlinker/ImageConverter, gsc-tool, companion `mod.ff`, license texts and linker patch |
| Docs | README, ARCHITECTURE, USAGE, LIMITATIONS, t6_gap_analysis; several contradict each other |
| Data | `test_dump`, `zone_dump`, `lsm`, `hjents`, project extracts and normalized JSON |
| Normalized Area51 | 432 model entries, 2,661 material entries, 4,075 image entries; empty effects/sounds/sound_files collections. JSON top-level entity/script key counts are not entity/script asset counts |
| Discovered tools | Source doctor found OAT tools, world linker, gsc-tool, T5/T6/IW5 PC installations; optional texconv absent |

Doctor verifies discovery, not tool format coverage. It also saves its discovered settings to the existing user toolchain configuration. The original `Build.ps1` may install dependencies and remove the obsolete pathlib package; this audit instead used the installed environment and a separate build output directory.

## Uploaded README versus implementation

| Claim | Audit finding |
|---|---|
| Every source asset is parsed | False as a universal statement: world buffers, original collision, FX and sound payloads are not all decoded; inventory/name tracking is not payload recovery |
| No public T6 BSP compiler exists | Obsolete. A world-capable experimental OAT backend is bundled and invoked. The public PR remains open/WIP at audit time |
| 122 tests pass | Stale: 240 baseline, 244 after this patch |
| Der Riese build, counts, 79% overall | Historical fixture claims; no corresponding retained report/artifact here to reproduce them |
| Scripts 99%, every script compiles | Parser/compiler infrastructure and tests exist. Syntax/bytecode validation does not prove runtime builtins, dependency residency, zombie systems or objectives |
| Geometry 89% | Model conversion/LOD fallback is separate from architecture recovery. Floors inferred from path nodes omit walls, ceilings, terrain and many openings |
| Materials 97% | Behaviour matching against target material data is useful but confidence is heuristic, not rendered-image equivalence |
| Lighting ports faithfully | Copying keys does not reproduce a light bake, probes, exposure response or color grading |
| Entities 97%, identical format | Text syntax similarity does not preserve classname semantics, brush-model references, triggers or source gameplay |
| Sound/FX scores | Mostly substitution coverage/confidence, not recovery of original payloads |
| Ships no game assets/binaries | Packaging recursively includes `tools`, including a companion fastfile. Inspect provenance before repeating this distribution claim |
| Linked with no errors means success | Only a build-stage result. The patch now exposes independent unknown runtime/visual evidence |

The original README and LIMITATIONS are preserved with prominent correction notices rather than silently rewriting the historical measurements.

## Actual limits and transferable content

Public primary evidence: [OAT PR #539](https://github.com/Laupetin/OpenAssetTools/pull/539) provides experimental world loading/compilation. The pinned [GfxWorldLinker source](https://raw.githubusercontent.com/LJW-Dev/OpenAssetTools/e4fb8b4708f780bb2dccba0792e18fefa57f3be8/src/ObjLoading/Game/T6/BSP/Linker/GfxWorldLinker.cpp) uses one visibility cell, no portals, one AABB node, placeholder lighting/probe data, and guards 65,535 static surfaces and static models. These are backend constraints, not proof that no better T6 backend can exist. Its 16-bit surface indices require appropriate partitioning; they do not imply a 65,535-vertex limit for an entire map.

GfxWorld, ClipMap, ComWorld and MapEnts must agree on geometry, bounds, indices and references. Renaming or repacking a foreign `.d3dbsp` or `.ff` cannot perform this translation. ComWorld primarily carries world-light information; it should not be described as the collision asset. Exact target limits must come from the pinned backend and target structures, not copied numbers from another engine.

| Domain | Recover/translate | Substitute or redesign | Required next data/tooling |
|---|---|---|---|
| Geometry | Source positions, normals, tangents, UVs, surface materials, static placements, brush models | Split oversized surfaces/models; lower LOD only explicitly | T5 OAT world dumper; validated neutral world mesh input; per-source adapters |
| Collision | Brush planes, triangle collision, contents/surface flags, submodels and trigger associations | Simplified hulls where exact representation is unavailable | ClipMap exporter, target flag mappings, trace/walk regression fixtures |
| Materials/textures | Images, mip levels, bindings, UV semantics, selected material constants | Match target techniques; approximate unsupported PBR/terrain/decals | Typed material mapping, DDS/IWI checks, UV/normal orientation tests and rendered comparisons |
| FX | Emitter timing, attachment, textures and effect dependency graph where a decoder exists | Target effects or rebuilt effects with acknowledged losses | Per-engine FX extraction plus proven T6 authoring support; current name matching alone is insufficient |
| Sound | Owned source audio and aliases where format support permits; loops, pitch, distance and channels | Target aliases only as a fallback | PC bank/stream extractor and T6 soundbank/alias writer with duration/loop checks |
| Scripts | Source/AST structure and selected known API mappings | Rewrite engine/game-mode systems and unavailable APIs | Target builtin/signature database, dependency closure, scripted smoke scenarios |
| Entities | Origins, rotations, stable text properties | Source class behaviour, objectives, interactables | Typed entity adapters and preservation of brush/submodel links |
| Lighting | Sun/point-light metadata and source lighting records for reference | Rebake/reconstruct target lightmaps, lightgrid and probes | Target-compatible bake/export workflow and exposure/vision mappings |
| Fastfiles | Target zone descriptions, compiled T6 scripts, dependency references | Backend-specific serialization, runtime naming rules | Pinned OAT source/build recipe, asset-table inspection and target runtime tests |

The current model converter enforces 65,535 vertices per LOD and faces per surface and can promote a smaller LOD. This is an implemented policy; wider engine-limit claims need backend-specific validation. Bigger maps also face memory, visibility, entity and script budgets. No single geometry conversion solves gameplay differences.

## What H1 contributes to a PC-to-PC tool

H1 is a C# solution with Core, CLI and Desktop projects and self-contained published applications. It is designed for H1 PC → H1 PS4. Its README reports 95-stage Dome/Rust builds, native deserialization checks, shader scoping fixes and pending console verification. No `.ff`, `.pak`, `.gnf`, `.dds`, `.wav`, `.mp3` or build-manifest files were found in the supplied H1 tree, so those map claims cannot be rerun from this folder alone.

Useful inspected components:

- `Stages/World/ParseMapGfxworld.cs`: typed array, alias, string and asset-reference inventory with cursor/end checks. Excellent pattern for a source exporter; it is not a T5/T6 parser.
- `Stages/Collision/ParseMapCollision.cs`: explicit relocation tracking, collision arrays and asset references. Its 640-byte root assumption and H1 table conventions must not be copied as T6 layouts.
- `Stages/World/PortMapGfxworld.cs`: H1-specific source slices and PS4 fixups; not a geometry-to-T6 compiler.
- Models, materials, image, audio, FX, script and verification stages: useful separation of extraction, conversion, assembly and validation. Port the methods conceptually or reuse licensed code after establishing provenance.
- Container header/codec: streamfile records, framing, compression and bounded container processing. CLI explicitly says decoding is not cryptographic decryption or signature authentication.
- PC layouts and entity tokens: H1 metadata, useful for a future H1-PC reader. They do not establish target BO2 offsets or semantics.
- GNF tiling, PSSL generation, PS4 shaders and SysV loader execution are unnecessary for this PC target.

Rights status is unresolved, not “legally usable” by possession alone. No general H1 source license was found. The folder contains PS4 loader segment binaries, a ~297 MB `hmw_dump.exe`, a shader decompiler and a Microsoft compiler DLL. These are not imported or redistributed by this patch. Ownership/provenance and applicable redistribution permissions need establishing before code or payload reuse. The libsndfile notice is specific to that component, not a license for the whole project. The audit does not certify legal rights to any game data.

OAT's supplied GPL text and source/patch references are relevant to distributing modified OAT. A separate process boundary alone should not be advertised as a blanket GPL exemption. Keep corresponding-source and third-party notices with reproducible releases; the [GNU GPL FAQ](https://www.gnu.org/licenses/gpl-faq.html) discusses aggregation and combined programs.

H1 CLI help runs. Its source requests .NET SDK 10.0.112; only 3.1.417 and 9.0.203 are installed. A source rebuild/native map validation was therefore not performed. `NativeSelfTest.cs` is a one-byte placeholder in this snapshot; no standalone test project was found. README-reported texture tests are not an available regression suite here.

## Prioritized implementation plan

1. **P0 — evidence and reproducibility (started in this audit).** Separate input generation, linked output, structural checks, runtime loading, playability and visual fidelity. Hash source/tool/output inputs and save independent stage logs. Acceptance: linker success cannot mark gameplay verified. Four new regression cases cover that distinction.
2. **P1 — recover one complete T5 PC world.** Add an OAT-side dumper against a pinned public T5 loader/structures; emit surface buffers, material names and transforms plus collision as a separate artifact. Extend CODIR beyond surface statistics and connect the real geometry to `build_world_gltf`. Preserve units, winding, UVs, tangents and brush-model identity. Acceptance: known source/output triangle counts, bounds and material assignments match; malformed/truncated buffers reject cleanly. Then compile a small extracted room before a full map. Do not trust the old document's claim that every T5 structure loads correctly without a fixture test.
3. **P1 — independent collision and runtime validation.** Export ClipMap brushes/tris, contents and triggers, maintain submodel mapping; verify player traces, stairs, doors, projectiles, spawn safety and world bounds. Acceptance: recorded T6 loading and collision scenarios on the same output hash. Path-node floors remain an explicitly selected preview/fallback.
4. **P2 — full PC asset closure.** Recover sibling-zone/stream dependencies, original audio and FX where readers exist; split oversized meshes rather than silently dropping detail; validate target shader bindings. Acceptance: missing assets enumerated by name and provenance, no silent stand-ins.
5. **P2 — gameplay adapters.** First ship one verified MP map; add T5 zombies as a separate milestone with rounds, doors, power, perks, spawns and networking tests. Acceptance: source-specific behavioural checklist, not just script compilation.
6. **P3 — lighting and scale.** Add bake/probe support and spatial visibility improvements to the pinned backend. Acceptance: interior/exterior visual comparisons and repeatable CPU/GPU/memory budgets for large maps.
7. **P3 — broaden sources incrementally.** Establish T6-native baseline, then T5, IW4/IW5/IW3, T4, and H1-PC/newer engines with actual exporter fixtures. A plugin label or a recognized file header is never evidence of complete map support. Maintain a matrix per source version and asset type.

## Changes and validation in this audit

Patched fidelity JSON with `build_complete`, `port_complete=false`, and a `verification` object. It records glTF preparation and linker success separately; structural, runtime and visual checks remain null/unknown. Legacy `complete` remains build-only for CLI compatibility and is explicitly explained. CLI rendering now says runtime/visual status is unverified. Replaced the obsolete `WORLD_NO_BSP_COMPILER` diagnostic with a warning about experimental compilation and missing source architecture. Added README/LIMITATIONS correction notices.

Baseline: 240 tests passed. Patched suite: 244 passed. Application packaging and smoke-test results are recorded in `validation.txt`. Backups and a reviewable patch are retained in the audit workspace/output. No map was installed or launched, no console binaries/assets were copied, and no universal-port claim is made. The implementation here improves trustworthy reporting; the source-world exporter and the later roadmap are not implemented by this patch.
