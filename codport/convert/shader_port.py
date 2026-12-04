"""
A Black Ops model material drawn with Black Ops' own shaders (codport.shaders.lit), not with the
Black Ops II technique set the matcher picked.

The matcher's choice is the nearest stock look; the port is the look: the M1911's shine, George's
cloth and sparkle, the colour-detail camo, the lighting maths all come out as Black Ops computed
them. Every carried technique is checked offline first (tools/diagnostics/shader_harness.py: Black
Ops' programs and the translation run on the same inputs and must agree); a material with a pass that
cannot be carried, or that disagrees, keeps the matcher's set.

The material is rewritten around the ported set: Black Ops' own textures and constants under the
names its shaders bind (in ascending hash order, as Black Ops II walks the tables), and each ported
technique's render state from Black Ops' own state bits for that technique.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.shaders.translate import r_hash

#: Black Ops II techniques a ported material must carry itself (when its stock set draws them): the
#: shadow map and every lit technique a model is drawn with under the sun, a spot or omni
#: light. A material whose stock set draws them all the Black Ops way or not at all keeps one look.
#: Unlit and emissive (2, 3) are the fullbright debug views, and Black Ops' sw4 sets fill them with
#: Radiant's preview shader, so they may stay stock.
REQUIRED = (1, 4, 5, 6, 7, 8, 13, 14)
#: Black Ops II world sets the port replaces (the lit surfaces and the water, the ones reading the lightmap).
#: `wc_lit`: the bullet marks' sets (codport.bo2.impact_marks). They draw with the world's own vertex shaders
#: (pimp_shader_lmap_*, the same in wc_lit_sm_b0c0n0s0_w16w6e35 and every wpc_lit_sm_b0c0n0s0) and route the
#: vertex alike, lightmap coordinate included.
WORLD_TEMPLATES = ("wpc_lit", "wpc_cod7water", "wpc_unlitdecalblend", "wpc_shadowcaster", "wc_lit")
#: Black Ops II effect sets the port replaces (particles and effect models, drawn in the unlit and emissive
#: slots), and the Black Ops sets it takes them from.
# Particle clouds stay on Black Ops II's own sets: their emitters demand the particlecloud family
# (validators._check_draw_families, MAT_WRONG_DRAW_FAMILY; a mismatch aborts the level at precache).
EFFECT_TEMPLATES = ("effect_", "distortion_")
EFFECT_SOURCES = ("effect", "mc_effect", "particlecloud", "particle_cloud", "distortion", "water_particle", "flamethrowerfx")
#: Black Ops material values Black Ops II's material format has no counterpart for (OAT JsonMaterial:
#: alphaTest "ge255" and the "waterMap" texture semantic exist for T5 only).
T5_ONLY_ALPHA_TESTS = {"ge255"}
#: Where a material reading the frame goes: the sort key stock Black Ops II world surfaces drawn over the
#: opaque world use most (wpc litTrans: 12, 24, 40).
FRAME_READER_SORT_KEY = 24
T5_SEMANTICS = {"waterMap": "2D"}
#: Black Ops' hero-lit technique sets (viewmodel weapons, the players' heads): kept on Black Ops II's hero sets.
HERO_MARK = "_hero"
#: A ported material's copy of a source image the converter rewrote for Black Ops II's stock shaders.
BO1_SOURCE_SUFFIX = "_bo1src"
#: Black Ops' packs with red and blue black, green white or a mask (`~$black-r&$white-r&$black-r&...`).
#: A ported shader that reads one by channel (the cliffs' green mask) gets the pack; one that reads its rgb as
#: a specular colour keeps the converter's neutral grey: read as it is, the pack is pure green, and v131's snow
#: drifts by Quick Revive reflected it ("weird patch of reflective green") where Black Ops shows none.
PACKED_COLOUR_PREFIX = "~$black-r&"


def components_read(disassembly: str, texture_register: int) -> set[str]:
    """
    The channels of texture `t<register>` a compiled pixel shader goes on to read: each sample of it, followed
    through the instructions after it until its destination is written over.
    """
    lines = [l.strip() for l in disassembly.splitlines() if l.strip() and not l.lstrip().startswith(("//", "dcl"))]
    dot = {"dp2": 2, "dp3": 3, "dp4": 4}
    found: set[str] = set()
    for i, line in enumerate(lines):
        m = re.match(r"(sample\w*|ld\w*)\s+(r\d+)\.(\w+),.*\bt%d\." % texture_register, line)
        if not m:
            continue
        reg, live = m.group(2), set(m.group(3))
        for later in lines[i + 1:]:
            parts = [x.strip() for x in later.split(None, 1)[1].split(",")] if " " in later else []
            if not parts:
                continue
            op = later.split()[0].split("_")[0]
            dest = parts[0]
            dmask = dest.split(".")[1] if "." in dest else "xyzw"
            for src in parts[1:]:
                sm = re.match(r"-?\|?(r\d+)\.(\w+)", src)
                if not sm or sm.group(1) != reg:
                    continue
                swz = sm.group(2)
                if len(swz) == 1:
                    used = set(swz)
                elif op in dot:
                    used = set(swz[:dot[op]])
                else:
                    used = {swz["xyzw".index(c)] for c in dmask if "xyzw".index(c) < len(swz)}
                found |= used & live
            if dest.split(".")[0] == reg:
                live -= set(dmask)
                if not live:
                    break
    return found


#: Checked in the harness (one representative of each shader family).
CHECKED = (1, 2, 3, 4, 5, 6, 7, 13)


#: Names stock Black Ops II technique sets bind from a material, to name a default entry by its hash.
KNOWN_TEXTURE_NAMES = ("normalMap", "colorMap", "specularMap", "detailMap", "colorDetailMap", "occMap",
                       "detailNormalMap", "alphaRevealMap", "SpecularAndGloss")
KNOWN_CONSTANT_NAMES = ("occlusionAmount", "detailScale", "colorDetailScale", "envMapParms", "colorTint",
                        "alphaRevealParms", "falloffParms", "uvScroll", "featherParms")


#: Black Ops II copies the frame for a material only when its gameFlags ask (R_SetupNeedResolve): 0x400
#: resolves the opaque frame once for everything drawn after it (stock wpc_cod7water: 2 NO_MARKS 10 200
#: 400), 0x800 resolves before the material's own draw list (stock distortion: 100 800). Black Ops' flags
#: carried as they were ask for neither, so the port's sea read a stale copy: its shallows and a wading
#: player's view glowed white (zombie_coast v125-v129).
RESOLVE_OPAQUE_FLAG = "400"
RESOLVE_LIST_FLAG = "800"


def prepass_depth_state(bits: list[dict[str, Any]], entry: list[int]) -> dict[str, Any] | None:
    """Black Ops' depth prepass state (technique 0), when it lays depth down under an alpha test."""
    k = entry[0] if entry else -1
    if k is None or k < 0 or k >= len(bits):
        return None
    state = bits[k]
    if not state.get("depthWrite") or str(state.get("alphaTest") or "disabled") == "disabled":
        return None
    return state


def lays_own_depth(bits: dict[str, Any], prepass: dict[str, Any]) -> dict[str, Any]:
    """
    A colour pass that only blends over the depth Black Ops' prepass laid down, made to lay it itself.

    The port leaves the depth prepass out (codport.shaders.lit), so the lit pass draws its own depth. Black
    Ops' tree canopies split the two: the prepass writes the leaves' depth under `ge128`, and the lit pass
    blends `srcalpha` with no depth write. Alone, that pass left the spawn bush see-through, every leaf
    blended over whatever was drawn later (master list: "Bush in spawn is very transparent"). Black Ops
    II's own canopies (mc_treecanopy_*) draw cut out: the prepass's alpha test, no blend, depth written.
    """
    if bits.get("depthWrite") or not bits.get("colorWriteRgb", True):
        return bits
    if (bits.get("srcBlendRgb"), bits.get("dstBlendRgb")) != ("srcalpha", "invsrcalpha"):
        return bits
    alpha = str(prepass.get("alphaTest") or "ge128")
    if alpha in T5_ONLY_ALPHA_TESTS:
        alpha = "ge128"
    return dict(bits, depthWrite=True, alphaTest=alpha, blendOpRgb="disabled", srcBlendRgb="one",
                dstBlendRgb="zero", blendOpAlpha="disabled", srcBlendAlpha="one", dstBlendAlpha="zero")


def with_resolve_flag(game_flags: Any, camera_region: str) -> list[str]:
    """`game_flags` (OAT's list of hex strings and names) asking Black Ops II to copy the frame first."""
    flags = [str(f) for f in (game_flags or [])]
    if RESOLVE_OPAQUE_FLAG in flags or RESOLVE_LIST_FLAG in flags:
        return flags
    return flags + [RESOLVE_OPAQUE_FLAG if camera_region.startswith("lit") else RESOLVE_LIST_FLAG]


def read_water_waves(extracted: Path) -> dict[str, tuple[float, ...]]:
    """
    Black Ops' water wave dvars as the map's own scripts set them (zombie_coast.gsc: SetDvar(
    "r_waterWaveAmplitude", "6 4 8 2") ...); the ported water shaders take their Gerstner waves from them.
    """
    import re

    waves: dict[str, tuple[float, ...]] = {}
    pattern = re.compile(r'SetDvar\(\s*"(r_waterWave\w+)"\s*,\s*"([^"]*)"\s*\)', re.I)
    for folder in ("maps", "clientscripts"):
        for script in sorted((Path(extracted) / folder).rglob("*.*sc")) if (Path(extracted) / folder).is_dir() else []:
            try:
                text = script.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for name, value in pattern.findall(text):
                try:
                    vals = tuple(float(v) for v in value.split())
                except ValueError:
                    continue
                if len(vals) == 4:
                    canonical = next((k for k in ("r_waterWaveAngle", "r_waterWaveWavelength", "r_waterWaveAmplitude",
                                                  "r_waterWavePhase", "r_waterWaveSteepness", "r_waterWaveSpeed")
                                      if k.lower() == name.lower()), name)
                    waves.setdefault(canonical, vals)
    return waves


def _entry_hash(entry: dict[str, Any]) -> int:
    h = entry.get("nameHash")
    return int(h) if h is not None else r_hash(str(entry.get("name") or ""))


def _named(h: int, names: tuple[str, ...]) -> dict[str, Any]:
    name = next((n for n in names if r_hash(n) == h), None)
    return {"name": name} if name else {"nameHash": h, "nameStart": "?", "nameEnd": "?"}


@dataclass
class ShaderPortResult:
    techset: str | None = None
    payload: dict[str, Any] | None = None
    images: list[str] = field(default_factory=list)
    reason: str = ""
    ported: list[int] = field(default_factory=list)


class ShaderPorter:
    """Ports materials one by one, caching technique sets, templates and harness results."""

    def __init__(self, extracted: Path, zone_raw: Path, template_roots: list[Path], check: bool = True,
                 source_roots: list[Path] | None = None, archived_images: set[str] | None = None):
        self.extracted = Path(extracted)
        # Where Black Ops' technique sets and shaders are: the map's own dump, then the shared zones'
        # (a material from common_zombie names a set only that dump holds).
        self.source_roots = [self.extracted] + [Path(r) for r in (source_roots or []) if Path(r).is_dir()]
        self.zone_raw = Path(zone_raw)
        self.check = check
        self._templates: dict[str, Path] = {}
        for root in template_roots:
            for p in Path(root).glob("*/techniquesets/*.json"):
                self._templates.setdefault(p.stem, p)
        # Images the source game's loose archives hold: recovered before linking (texture_closure).
        self.archived_images = {n.lower() for n in (archived_images or set())}
        self._checked: dict[str, str] = {}      # pass key -> "" (ok) or the reason it failed
        self.written: dict[str, str] = {}       # ported technique set name -> source technique set
        self.stats: dict[str, int] = {"ported": 0, "kept": 0}
        self.reasons: dict[str, int] = {}
        # World surfaces share one lightmap image, so they port together or not at all: every world
        # material whose stock set reads the lightmap (customSamplerFlags bit 1) must carry, since the
        # ported ones read it in Black Ops' layout (lightmap_t5 "bo1") and the rest in Black Ops II's.
        self.world_ported: dict[str, dict[str, Any]] = {}   # name -> the payload before the port
        self.lightmap_blockers: list[str] = []
        self.water_waves = read_water_waves(self.extracted)

    def _fail(self, reason: str) -> ShaderPortResult:
        key = reason[:100]
        self.reasons[key] = self.reasons.get(key, 0) + 1
        self.stats["kept"] += 1
        return ShaderPortResult(reason=reason)

    def port(self, name: str, payload: dict[str, Any], optional: bool = False) -> ShaderPortResult:
        """`optional`: not one of the world's own surfaces (a bullet mark), so it never holds the world back."""
        world = name.startswith("wc/")
        if optional:
            return self._port(name, payload, world)
        template_name = str(payload.get("techniqueSet") or "")
        template_path = self._templates.get(template_name)
        reads_lightmap = False
        if world and template_path is not None:
            try:
                tpl = json.loads(template_path.read_text(encoding="utf-8"))
                reads_lightmap = any(int(p.get("customSamplerFlags") or 0) & 2 for t in tpl.get("techniques") or []
                                     for p in (t or {}).get("passArray") or [])
            except (OSError, ValueError):
                reads_lightmap = True
        result = self._port(name, payload, world)
        if world:
            if result.payload is not None:
                self.world_ported[name] = copy.deepcopy(payload)
            elif reads_lightmap:
                self.lightmap_blockers.append(name)
        return result

    def _port(self, name: str, payload: dict[str, Any], world: bool) -> ShaderPortResult:
        from codport.shaders import d3d
        from codport.shaders.lit import port_techset, write_techset

        template_name = str(payload.get("techniqueSet") or "")
        if world:
            if not template_name.startswith(WORLD_TEMPLATES):
                return self._fail(f"world technique set {template_name.split('_')[0]} is not ported")
        elif not template_name.startswith(("mc_",) + EFFECT_TEMPLATES):
            return self._fail("not a model material")
        effect = template_name.startswith(EFFECT_TEMPLATES)
        source_file = self.extracted / "materials" / f"{name}.json"
        if not source_file.is_file():
            return self._fail("no source material")
        source = json.loads(source_file.read_text(encoding="utf-8"))
        source_techset = str(source.get("techniqueSet") or "")
        wanted_source = ("wc_",) if world else (EFFECT_SOURCES if effect else ("mc_",))
        if (not source_techset.startswith(wanted_source)
                or any(k in source_techset for k in ("reflex", "reticle"))):
            return self._fail(f"source technique set {source_techset} is not ported")
        if HERO_MARK in source_techset:
            # Black Ops lit its hero models (the gun in hand, the characters' heads) from the light-grid texel
            # alone; Black Ops II lights them through its hero sets, per-object SH in the vertex shader
            # (gridLightingSH0-2, mc_lit_sm_r0c0n0s0_7426e277, which Treyarch gave the Black Ops guns it kept).
            # Drawn with Black Ops' own shader the M1911's body went black, only the sun's highlights left
            # (v129-v131; the same black M1911 the hero set cured in v83-R4).
            return self._fail("hero-lit sets keep Black Ops II's hero lighting")
        root = next((r for r in self.source_roots if (r / "techniquesets" / f"{source_techset}.json").is_file()), None)
        if root is None:
            return self._fail("source technique set not in the dump")
        template_path = self._templates.get(template_name)
        if template_path is None:
            return self._fail(f"stock technique set {template_name} not cached")
        if not d3d.available():
            return self._fail("no HLSL compiler")
        template = json.loads(template_path.read_text(encoding="utf-8"))
        ported = port_techset(root, source_techset, template, source, template_root=template_path.parents[1],
                              water_waves=self.water_waves, world_geometry=world, effect_geometry=effect)
        tpl_techniques = template.get("techniques") or []
        lit = any(tpl_techniques[t] for t in range(4, 26) if t < len(tpl_techniques))
        required = REQUIRED if lit else REQUIRED + (2, 3)
        missing = [t for t in required if t < len(tpl_techniques) and tpl_techniques[t] and t not in ported.state_map
                   and t in ported.kept and "no such technique" not in ported.kept[t]]
        if missing:
            return self._fail(f"not carried: {ported.kept[missing[0]]}")
        if not ported.state_map:
            return self._fail("nothing carried")

        if self.check:
            reason = self._harness(root, source_techset, source, template, ported)
            if reason:
                return self._fail(f"harness: {reason}")

        # Textures and constants, Black Ops' own, under the names its shaders bind.
        by_hash = {}
        for t in source.get("textures") or []:
            h = t.get("nameHash") if t.get("nameHash") is not None else r_hash(t.get("name", ""))
            by_hash[int(h)] = t
        textures, images = [], []
        for texture_name in sorted(ported.material_textures, key=r_hash):
            t = by_hash.get(r_hash(texture_name))
            if t is None:
                from codport.shaders.lit import DEFAULT_TEXTURES

                t = {"image": DEFAULT_TEXTURES[texture_name], "semantic": "2D",
                     "samplerState": {"clampU": False, "clampV": False, "clampW": False,
                                      "filter": "linear", "mipMap": "nearest"}}
            image = str(t.get("image") or "")
            if (not image.startswith(("$", ",")) and not (self.zone_raw / "images" / f"{image}.iwi").is_file()
                    and image.lower() not in self.archived_images):
                return self._fail(f"image {image} was not converted")
            if not (image.startswith(PACKED_COLOUR_PREFIX) and self._reads_as_colour(ported, texture_name)):
                image = self._source_bytes(image)
            semantic = t.get("semantic") or "2D"
            textures.append({"name": texture_name, "semantic": T5_SEMANTICS.get(semantic, semantic), "image": image,
                             "isMatureContent": False, "samplerState": copy.deepcopy(t.get("samplerState") or {})})
            images.append(image)
        constants = [{"name": n, "literal": [float(v) for v in ported.material_constants[n][:4]]}
                     for n in sorted(ported.material_constants, key=r_hash)]
        self._fill_kept_tables(ported.json, payload, textures, constants)
        textures.sort(key=_entry_hash)
        constants.sort(key=_entry_hash)

        # Render state: Black Ops' own for each ported technique, the stock material's for the rest.
        out = copy.deepcopy(payload)
        state_bits = list(out.get("stateBits") or [])
        entry = list(out.get("stateBitsEntry") or [-1] * len(tpl_techniques))
        src_bits = source.get("stateBits") or []
        src_entry = source.get("stateBitsEntry") or []
        prepass = prepass_depth_state(src_bits, src_entry)
        for t6, t5 in ported.state_map.items():
            k = src_entry[t5] if t5 < len(src_entry) else -1
            if k is None or k < 0 or k >= len(src_bits):
                continue
            bits = src_bits[k]
            if t6 >= 2 and prepass is not None:
                bits = lays_own_depth(bits, prepass)
            if bits.get("alphaTest") in T5_ONLY_ALPHA_TESTS:
                # The test itself is compiled into the port's pixel shader; the state names the nearest mode.
                bits = dict(bits, alphaTest="ge128")
            if bits not in state_bits:
                state_bits.append(copy.deepcopy(bits))
            while len(entry) <= t6:
                entry.append(-1)
            entry[t6] = state_bits.index(bits)
        for t6, tech in enumerate(ported.json.get("techniques") or []):
            if not tech and t6 < len(entry):
                entry[t6] = -1
        out.update({"techniqueSet": ported.name, "textures": textures, "constants": constants,
                    "stateBits": state_bits, "stateBitsEntry": entry})
        # A technique reading the frame or its depth (resolved post-sun, resolved scene, float z) must be drawn
        # after they exist: Black Ops sorts its water at 16, after the opaque world; in Black Ops II's opaque
        # region the copies are not made yet (zombie_coast's ported sea drew white in litOpaque, v125-v128).
        reads_frame = any(int((t or {}).get("flags") or 0) & 0x43 for t in ported.json.get("techniques") or [])
        if reads_frame and out.get("cameraRegion") in ("litOpaque", "emissiveOpaque", "none", None):
            lit = any(ported.json["techniques"][t] for t in range(4, 26) if t < len(ported.json["techniques"]))
            out["cameraRegion"] = "litTrans" if lit else "emissiveTrans"
            out["sortKey"] = max(int(out.get("sortKey") or 0), FRAME_READER_SORT_KEY)
        if any(int((t or {}).get("flags") or 0) & 0x3 for t in ported.json.get("techniques") or []):
            out["gameFlags"] = with_resolve_flag(out.get("gameFlags"), str(out.get("cameraRegion") or ""))
        if ported.name not in self.written:
            write_techset(ported, self.zone_raw)
            self.written[ported.name] = source_techset
        self.stats["ported"] += 1
        return ShaderPortResult(ported.name, out, images, "", sorted(ported.state_map))

    @staticmethod
    def _reads_as_colour(ported: Any, texture_name: str) -> bool:
        """Whether any ported pixel shader reads the texture's red or blue channel (its rgb as a colour)."""
        from codport.shaders import d3d

        h = r_hash(texture_name)
        for tech in ported.json.get("techniques") or []:
            for p in (tech or {}).get("passArray") or []:
                regs = [int(a.get("location") or 0) & 0xFF for a in p.get("args") or []
                        if a.get("type") == 2 and int(a["u"]["value"]) == h]
                code = ported.shaders.get(f"ps_{(p.get('pixelShader') or {}).get('name')}.cso")
                if regs and code and components_read(d3d.disassemble(code), regs[0]) & {"x", "z"}:
                    return True
        return False

    def _source_bytes(self, image: str) -> str:
        """
        The image as Black Ops' own shader reads it. The image converter rewrites Black Ops' channel-packed
        specular maps in place as a neutral grey for Black Ops II's stock shaders (images.py
        _neutral_packed_specular), but a ported shader reads the pack by channel (red the specular, green
        the white mask, alpha the gloss): on the neutral grey the power-ups' gold and the M1911's steel
        came out near black (v129). A ported material binds the untouched source under its own name.
        """
        workspace = self.extracted.parent
        if not (workspace / "converted" / "textures" / f"{image}.neutral.dds").is_file():
            return image
        from codport.formats.iwi import fit_image_name

        name = fit_image_name(f"{image}{BO1_SOURCE_SUFFIX}")
        target = self.zone_raw / "images" / f"{name}.iwi"
        if target.is_file():
            return name
        from codport.bo2.primary_lights import dds_to_iwi
        from codport.formats.dds import ensure_block_compressed

        for folder in (workspace / "recovered_images", self.extracted / "images"):
            source = folder / f"{image}.dds"
            data = dds_to_iwi(source) if source.is_file() else None
            if source.is_file() and not data:
                # An uncompressed source: block-compressed as the converter would, channels untouched.
                staged = workspace / "converted" / "textures" / f"{image}{BO1_SOURCE_SUFFIX}.dds"
                if ensure_block_compressed(source, staged)[0]:
                    data = dds_to_iwi(staged)
            if data:
                target.write_bytes(data)
                return name
        return image

    @staticmethod
    def _fill_kept_tables(techset: dict[str, Any], payload: dict[str, Any], textures: list[dict[str, Any]],
                          constants: list[dict[str, Any]]) -> None:
        """
        Every material texture and constant any pass binds -- the kept stock techniques' too (debug
        bumpmap binds normalMap on a material that has none) -- must be in the material's tables, or the
        renderer walks off them (the audit's material_argument_tables). Taken from the stock material the
        matcher made, else an engine default.
        """
        have_t = {_entry_hash(t) for t in textures}
        have_c = {_entry_hash(c) for c in constants}
        stock_t = {_entry_hash(t): t for t in payload.get("textures") or []}
        stock_c = {_entry_hash(c): c for c in payload.get("constants") or []}
        for tech in techset.get("techniques") or []:
            for p in (tech or {}).get("passArray") or []:
                for a in p.get("args") or []:
                    h = int(a["u"]["value"])
                    if a["type"] == 2 and h not in have_t:
                        entry = copy.deepcopy(stock_t.get(h)) if h in stock_t else {
                            **_named(h, KNOWN_TEXTURE_NAMES),
                            "semantic": "normalMap" if h == r_hash("normalMap") else "2D",
                            "image": "$identitynormalmap" if h == r_hash("normalMap") else "$white",
                            "isMatureContent": False,
                            "samplerState": {"clampU": False, "clampV": False, "clampW": False,
                                             "filter": "linear", "mipMap": "nearest"}}
                        textures.append(entry)
                        have_t.add(h)
                    elif a["type"] in (0, 6) and h not in have_c:
                        entry = copy.deepcopy(stock_c.get(h)) if h in stock_c else {
                            **_named(h, KNOWN_CONSTANT_NAMES), "literal": [0.0, 0.0, 0.0, 0.0]}
                        constants.append(entry)
                        have_c.add(h)

    def _harness(self, root: Path, source_techset: str, source: dict, template: dict, ported: Any) -> str:
        from codport.shaders.lit import t5_candidates

        from codport.shaders import harness
        src_ts = json.loads((root / "techniquesets" / f"{source_techset}.json").read_text(encoding="utf-8"))
        for t6 in CHECKED:
            if t6 not in ported.state_map:
                continue
            t5 = ported.state_map[t6]
            sp = src_ts["techniques"][t5]["passArray"][0]
            tp = template["techniques"][t6]["passArray"][0]
            key = json.dumps([sp, tp.get("vertexDecl"), source.get("constants")], sort_keys=True)
            if key not in self._checked:
                try:
                    r = harness.check_pass(root, sp, tp, source, n=128,
                                           water_waves=(self.water_waves or {}) if "water" in source_techset else None)
                    self._checked[key] = "" if r["ok"] else f"technique {t6} disagrees with Black Ops"
                except Exception as exc:  # noqa: BLE001 - anything unexpected keeps the stock set
                    import traceback

                    where = traceback.extract_tb(exc.__traceback__)[-1]
                    self._checked[key] = (f"technique {t6}: {type(exc).__name__}: {exc} "
                                          f"({Path(where.filename).name}:{where.lineno})")
            if self._checked[key]:
                return self._checked[key]
        return ""
