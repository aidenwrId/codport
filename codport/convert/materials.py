"""
Material conversion.

    source material -> behaviour signature -> ranked BO2 technique sets
                    -> parameter translation -> BO2 material JSON

The technique set is chosen by `TechsetMatcher` from behaviour, not from the
source shader's name. What this module adds is everything around that choice:
carrying the texture bindings across, rebuilding the render state in the form
OpenAssetTools expects, honouring manual overrides, and reporting every
substitution with its confidence.

One rule shapes the output: **technique sets are always emitted as references,
never embedded.** A rebuilt copy of a shared techset overrides the game's own
copy globally and black-screens the menu with nothing in the log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.bo2.schema import (
    SCHEMAS,
    T6_DEFAULT_TECHNIQUE_INDEX,
    T6_STATE_BITS_ENTRY_COUNT,
    AssetType,
)
from codport.bo2.techsets import (
    FX_RESERVED_FAMILIES,
    NON_WORLD_FORBIDDEN_FAMILIES,
    POOR_MATCH_THRESHOLD,
    SCREEN_ONLY_FAMILIES,
    TechsetMatch,
    TechsetMatcher,
    fx_draw_families,
    techset_family,
)
from codport.codir.material import BlendMode, CodirMaterial, Semantic
from codport.convert import water
from codport.core.confidence import Grade
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import ConversionContext, IMaterialConverter, Result

#: Black Ops' plain screen-space technique set, and Black Ops II's (see `_choose_techset`, step 3b).
SOURCE_2D_TECHSET = "2d"
PLAIN_2D_TECHSET = "trivial_9z33feqw"
#: Black Ops II's reflex and holographic reticle technique set, which projects its colour map to infinity
#: as Black Ops' `mc_reflexsight` does (see `_reflex_payload`).
REFLEX_TECHSET = "mc_sw4_3d_reticle_dynamic_9820jqfj"

#: CODIR semantic -> the slot name a BO2 material uses. These are the names
#: OpenAssetTools writes and the linker reads.
SEMANTIC_TO_SLOT: dict[Semantic, str] = {
    Semantic.COLOR: "colorMap",
    Semantic.NORMAL: "normalMap",
    Semantic.SPECULAR: "specularMap",
    Semantic.GLOSS: "specularMap",
    Semantic.OCCLUSION: "occlusionMap",
    Semantic.DETAIL: "detailMap",
    Semantic.DETAIL_NORMAL: "detailNormalMap",
    Semantic.EMISSIVE: "colorMap",
    Semantic.ALPHA: "alphaMap",
    Semantic.ENVIRONMENT: "envMap",
    Semantic.LIGHTMAP: "lightmapPrimary",
}

#: Render state per blend mode, in the stateBits vocabulary OAT uses.
BLEND_STATE: dict[BlendMode, dict[str, Any]] = {
    BlendMode.OPAQUE: {
        "blendOpRgb": "disabled", "srcBlendRgb": "one", "dstBlendRgb": "zero",
        "depthWrite": True, "alphaTest": "disabled",
    },
    BlendMode.ALPHA_TEST: {
        "blendOpRgb": "disabled", "srcBlendRgb": "one", "dstBlendRgb": "zero",
        "depthWrite": True, "alphaTest": "gt0",
    },
    BlendMode.BLEND: {
        "blendOpRgb": "add", "srcBlendRgb": "srcalpha",
        "dstBlendRgb": "invsrcalpha", "depthWrite": False,
        "alphaTest": "disabled",
    },
    BlendMode.ADD: {
        "blendOpRgb": "add", "srcBlendRgb": "one", "dstBlendRgb": "one",
        "depthWrite": False, "alphaTest": "disabled",
    },
    BlendMode.MULTIPLY: {
        "blendOpRgb": "add", "srcBlendRgb": "destcolor", "dstBlendRgb": "zero",
        "depthWrite": False, "alphaTest": "disabled",
    },
    BlendMode.SCREEN: {
        "blendOpRgb": "add", "srcBlendRgb": "one",
        "dstBlendRgb": "invsrccolor", "depthWrite": False,
        "alphaTest": "disabled",
    },
}

#: Sort keys by intent. Transparent surfaces must sort after opaque ones or
#: they render in the wrong order against the world.
SORT_KEY: dict[BlendMode, int] = {
    BlendMode.OPAQUE: 4,
    BlendMode.ALPHA_TEST: 4,
    BlendMode.BLEND: 44,
    BlendMode.ADD: 44,
    BlendMode.MULTIPLY: 44,
    BlendMode.SCREEN: 44,
}


#: Black Ops II's scope lens set: Treyarch's own optics (mtl_t6_attach_optic_acog_lens) draw through it,
#: glass with a quarter-strength reflection.
SCOPE_LENS_TECHSET_PREFIX = "mc_sw4_3d_optic_lens"


def scope_lens_techset(material: Any, db: Any) -> str | None:
    """
    Black Ops II's lens set for a Black Ops scope lens: a blended (`b0`) hero-lit model material named a lens.

    Matched by behaviour these took the plain lit glass set (mc_lit_sm_b0c0n0s0o0), whose reflection is not
    scaled by the lens's transparency, and the AUG's ACOG showed a dark warped image over the sight picture
    (v184: "you still can't really see through it"). Black Ops' own shader is not an option: hero-lit sets
    keep Black Ops II's hero lighting (codport.convert.shader_port). A scope's interior is not a lens.
    """
    name = str(getattr(material, "name", "")).lower()
    source = str(getattr(material, "source_techset", "") or "").lower()
    if "lens" not in name.rsplit("/", 1)[-1] or "interior" in name:
        return None
    if "_hero" not in source or "_b0" not in source:
        return None
    for techset in sorted(getattr(db, "techsets", None) or {}):
        if techset.startswith(SCOPE_LENS_TECHSET_PREFIX):
            return techset
    return None


def source_blend(bits: list[dict[str, Any]], state: Any) -> list[dict[str, Any]]:
    """
    The technique set's state bits with the source material's own colour blend on each pass that blends
    the same way. The set owns the state's shape, but one blend intent covers several equations, and the
    set's is not the source's: Black Ops draws the upgraded Scavenger's IR lens premultiplied (`one`,
    `invsrcalpha`), adding its blue in full; Black Ops II's `trivial` set blends `srcalpha`, which cut it
    to a tenth and left the plain world in the scope (zombie_coast v146). Only a pass whose intent
    already matches takes the source's factors (and its alpha test), so no material changes kind.
    """
    from codport.codir.material import classify_blend

    src, dst, op = (getattr(state, "blend_src", "") or "", getattr(state, "blend_dst", "") or "",
                    getattr(state, "blend_op", "") or "")
    if not src or not dst:
        return bits
    alpha = getattr(state, "alpha_test", "") or "disabled"
    wanted = classify_blend(src, dst, op, alpha)
    if wanted in (BlendMode.OPAQUE, BlendMode.ALPHA_TEST, BlendMode.UNKNOWN):
        return bits
    if not bits:
        return bits
    # The primary pass decides; passes the set blends otherwise on purpose (a snow blend layer's second
    # pass, a fire's lit pass) keep theirs.
    def factors(bit: dict[str, Any]) -> tuple[str, str, str]:
        return (bit.get("srcBlendRgb", ""), bit.get("dstBlendRgb", ""), bit.get("blendOpRgb", ""))

    primary = factors(bits[0])
    theirs = classify_blend(*primary, bits[0].get("alphaTest", ""))
    if theirs is not wanted or (primary[:2] == (src, dst) and bits[0].get("alphaTest", "") == alpha):
        return bits
    out = []
    for bit in bits:
        bit = dict(bit)
        if bit.get("colorWriteRgb", True) and factors(bit) == primary:
            bit.update({"srcBlendRgb": src, "dstBlendRgb": dst, "blendOpRgb": op or bit.get("blendOpRgb"),
                        "alphaTest": alpha})
        out.append(bit)
    return out


@dataclass
class ConvertedMaterial:
    name: str
    techset: str
    payload: dict[str, Any]
    images: list[str] = field(default_factory=list)
    match: TechsetMatch | None = None
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "techset": self.techset,
            "images": self.images,
            "confidence": round(self.confidence, 4),
            "grade": str(Grade.of(self.confidence)),
            "notes": self.notes,
            "match": self.match.to_dict() if self.match else None,
        }


class MaterialConverter(IMaterialConverter):
    """Converts CODIR materials into BO2 material assets."""

    def __init__(self, matcher: TechsetMatcher) -> None:
        self.matcher = matcher
        self.techsets_used: set[str] = set()
        self.converted: dict[str, ConvertedMaterial] = {}
        #: Technique set body -> the `wpc_` technique set with that body. Built
        #: once, because it is consulted for every world material.
        self._world_techsets: dict[str, list[str]] | None = None
        #: Material name -> the technique-set families its FX emitters demand.
        #: Built once from the package's effects; see `_fx_draw_constraint`.
        self._fx_families: dict[str, set[str]] | None = None

    @staticmethod
    def _techset_bodies(techset: str) -> list[str]:
        """
        Candidate descriptive bodies for a technique set name, best first.

        A name is `<family>_<body>[_<hash>]`. The family says what geometry the
        shader is for and the hash identifies the build, so the body carries the
        behaviour -- but only some games append a hash. Black Ops writes
        `wc_l_sm_r0c0n0s0`, Black Ops II writes `wpc_lit_sm_r0c0n0s0_1zzj1138`,
        so both readings are produced and whichever resolves is used.

        Black Ops also abbreviates `lit` to `l`, which is expanded here.
        """
        parts = techset.split("_")
        if len(parts) < 2:
            return []

        readings = ["_".join(parts[1:])]                 # no build hash
        if len(parts) >= 3:
            readings.append("_".join(parts[1:-1]))       # trailing build hash

        bodies: list[str] = []
        for body in readings:
            if body.startswith("l_"):
                body = "lit_" + body[2:]
            if body and body not in bodies:
                bodies.append(body)
        return bodies

    @staticmethod
    def _drop_feature(body: str) -> str:
        """
        The same shader body without its least significant optional feature.

        `lit_sm_r0c0n0s0x0` -> `lit_sm_r0c0n0s0`. The trailing group is
        letter+digit pairs naming optional shader inputs, so dropping the last
        pair asks for the nearest simpler shader. Returns "" when the trailing
        group is not a flag set -- `unlit_replace` is a word, and trimming two
        characters off it would invent a shader name.
        """
        parts = body.split("_")
        flags = parts[-1]
        if len(flags) < 4 or len(flags) % 2 != 0:
            return ""
        # Every pair must be a letter followed by a digit.
        if not all(
            flags[i].isalpha() and flags[i + 1].isdigit()
            for i in range(0, len(flags), 2)
        ):
            return ""
        return "_".join(parts[:-1] + [flags[:-2]])

    def _world_counterpart(self, techset: str, decal: bool | None = None) -> tuple[str, bool]:
        """
        The world-surface technique set matching this one, and whether it is exact.

        Returns ("", False) when Black Ops II has no world shader for it.

        Black Ops II draws BSP surfaces with the `wpc_` family and models with
        `mc_`. Black Ops does not separate them the same way: it names its world
        materials `wc/` but the technique sets carry over as model shaders.
        Handing a model shader to a world surface costs the surface its colour
        map, and the map draws as flat untextured geometry.

        On mp_area51 this resolves 81% of world materials exactly and a further
        17% to the same shader minus one optional feature; the rest have no world
        equivalent and are left to the behaviour matcher.

        Sets sharing a body differ by more than their build hash: stock
        `wpc_lit_sm_t0c0n0s0_weef63f3` is the opaque alpha-tested world shader
        (litOpaque, sort key 9, 4 materials) and `_1w68692e` its decal form (litTrans,
        12, one decal). Taking the first by name gave mp_area51's alpha-tested signs the
        decal form, so with `decal` known the variant stock uses that way is preferred.
        """
        if self._world_techsets is None:
            table: dict[str, list[str]] = {}
            for name in self.matcher.db.techset_names():
                if not name.startswith("wpc_"):
                    continue
                parts = name.split("_")
                if len(parts) < 3:
                    continue
                # Black Ops II world shaders always carry a build hash.
                body = "_".join(parts[1:-1])
                table.setdefault(body, []).append(name)
            self._world_techsets = table

        table = self._world_techsets
        for body in self._techset_bodies(techset):
            variants = table.get(body)
            if variants:
                return self._pick_world_variant(variants, decal), True

        for body in self._techset_bodies(techset):
            reduced = self._drop_feature(body)
            while reduced:
                variants = table.get(reduced)
                if variants:
                    return self._pick_world_variant(variants, decal), False
                reduced = self._drop_feature(reduced)

        return "", False

    def _learned_techset(self, material: CodirMaterial, context: ConversionContext) -> str | None:
        """
        The Black Ops II technique set Treyarch gave the source's technique set, where the source
        carries a material Black Ops II also has by name and every such material agrees.

        Only for model (`mc/`) materials, and only a mapping every kept material agrees on: one
        disagreement and nothing is learned for that technique set.
        """
        source = material.source_techset or ""
        # Only Black Ops' hero shaders (weapons and characters seen close): their Black Ops II
        # counterparts are the variants that read lightHeroScale -- 20 of 22 lit shaders in
        # `mc_lit_sm_r0c0n0s0_7426e277` and `..._s0o0_909j993q`, none in `..._7j414q0z`.
        if "_hero" not in source or not material.name.startswith("mc/"):
            return None
        votes = getattr(self, "_learned", None)
        if votes is None:
            votes = {}
            stock = self.matcher.db.stock_materials
            package = getattr(context, "package", None)
            for name, other in (getattr(package, "materials", None) or {}).items():
                kept = getattr(other, "source_techset", None)
                if kept and "_hero" in kept and name.startswith("mc/") and name in stock:
                    tally = votes.setdefault(kept, {})
                    tally[stock[name]] = tally.get(stock[name], 0) + 1
            self._learned = votes
        tally = dict(votes.get(source) or {})
        # A variant sampling an occlusion map (`o0`) only for a material that has one.
        has_occlusion = any("occlusion" in str(getattr(t, "slot", "") or getattr(t, "name", "") or t).lower()
                            for t in (getattr(material, "textures", None) or []))
        if not has_occlusion:
            tally = {t: n for t, n in tally.items() if "o0_" not in t} or tally
        if not tally:
            return None
        return max(sorted(tally), key=lambda t: tally[t])

    def _pick_world_variant(self, variants: list[str], decal: bool | None) -> str:
        """The variant of one world shader that stock materials use the way this one is used."""
        if len(variants) == 1 or decal is None:
            return variants[0]
        profiles = getattr(self.matcher.db, "techsets", None) or {}

        def fit(name: str) -> tuple[int, int]:
            profile = profiles.get(name)
            usage = int(getattr(profile, "usage", 0) or 0)
            decals = int(getattr(profile, "decal", 0) or 0)
            matching = decals if decal else usage - decals
            return (int(usage > 0 and matching * 2 > usage), matching)

        # `max` keeps the first of equals, so an unknown usage still resolves by name.
        return max(variants, key=fit)

    @staticmethod
    def _is_world_material(material: CodirMaterial, context: ConversionContext) -> bool:
        """Is this a material the compiled world draws its surfaces with?"""
        package = getattr(context, "package", None)
        world = getattr(package, "world", None) if package is not None else None
        extras = getattr(world, "extras", None) or {}
        return material.name in set(extras.get("world_materials") or ())

    @staticmethod
    def _is_source_decal(material: CodirMaterial) -> bool:
        """
        Whether Black Ops draws this material over other surfaces.

        Its `decal` camera region, or a sort key past the opaque ones: Black Ops world
        materials are 4 when opaque or alpha-tested and 12-43 when drawn on top.
        """
        state = getattr(material, "state", None)
        return getattr(state, "camera_region", "") == "decal" or int(getattr(state, "sort_key", 0) or 0) >= 9

    #: Black Ops names three camera regions; Black Ops II splits them by opacity.
    _SOURCE_REGIONS = {"lit": "litOpaque", "decal": "litTrans", "emissive": "emissiveTrans"}

    @staticmethod
    def _camera_region_for(techset: str, profile: Any, material: CodirMaterial) -> str:
        """
        The camera region: the technique set's own, which 263 of 265 use exactly one of.

        It decides how the surface is shaded and, on the world, which draw range it sits
        in. The source's value is its own engine's opinion -- Black Ops calls its skybox
        `lit`, Black Ops II needs `emissiveOpaque`, and a lit sky renders black.

        A set no stock material uses has nothing learned, and passing Black Ops' `lit`
        through put `wpc_unlitdecalblend_add` in the opaque range. It is inferred the way
        stock sets fall instead: unlit shaders that blend are emissiveTrans (15 stock
        materials), unlit replace is emissiveOpaque (8), lit shaders that blend are
        litTrans.
        """
        region = profile.dominant_camera_region("") if profile else ""
        if region:
            return region
        blend = getattr(material.state, "blend", None)
        blends = blend not in (None, BlendMode.OPAQUE, BlendMode.ALPHA_TEST)
        if "unlit" in techset:
            drawn_over = blends or any(word in techset for word in ("blend", "_add", "multiply", "screen"))
            return "emissiveTrans" if drawn_over else "emissiveOpaque"
        if blends:
            return "litTrans"
        return MaterialConverter._SOURCE_REGIONS.get(material.state.camera_region or "lit", "litOpaque")

    #: Regions nothing is blended into. Stock mp_nuketown_2020 holds only sort keys 4 and 9
    #: in them; 12 and up are the keys of surfaces drawn over others.
    _OPAQUE_REGIONS = frozenset({"litOpaque", "emissiveOpaque", "none"})
    _FIRST_DRAWN_OVER_KEY = 12

    @staticmethod
    def _sort_key_for(profile: Any, material: CodirMaterial, region: str = "") -> int:
        """
        The material's draw order inside its range.

        Black Ops and Black Ops II share the sort-key table: of 90 materials with the
        same name in mp_area51/mp_nuked and stock mp_nuketown_2020, 80 have the same key.
        So the source's key is kept whenever stock uses it with this technique set, and
        otherwise the set's own most-used key is taken (29 of 36 stock world sets use
        one) -- which is what turns Black Ops' alpha-tested 4 into 9 and its 43 into 40.
        Overwriting every blend with 44, a key no stock world material has, and every
        alpha test with the opaque 4 left decals and blend layers in no stock order.

        The key must also suit the region. `wpc_lit_sm_t0c0` is litOpaque on 5 stock
        materials (key 9) and litTrans on one (12); a Black Ops decal that takes the
        set's litOpaque region keeps 9 rather than its own 12.
        """
        source = int(getattr(material.state, "sort_key", 0) or 0)
        opaque = region in MaterialConverter._OPAQUE_REGIONS

        def fits(key: int) -> bool:
            return key < MaterialConverter._FIRST_DRAWN_OVER_KEY if opaque else True

        keys = getattr(profile, "sort_keys", None) if profile else None
        usable = {
            str(k): n for k, n in (keys or {}).items() if str(k).isdigit() and fits(int(k))
        }
        if usable:
            if str(source) in usable:
                return source
            return int(max(usable, key=usable.__getitem__))
        if source and fits(source):
            return source
        if opaque:
            return 9 if material.state.blend == BlendMode.ALPHA_TEST else 4
        return SORT_KEY.get(material.state.blend, 4)

    def _fx_draw_constraint(
        self, material: CodirMaterial, context: ConversionContext, findings: FindingLog
    ) -> tuple[str, frozenset[str]]:
        """
        The technique-set families the emitters drawing this material allow.

        Returns `(required family, forbidden families)`. `("", frozenset())`
        means no effect draws it and behaviour alone decides.

        This is the FX counterpart of the world's `wpc_`/`mc_` split: the
        family is a property of the geometry submitting the material, so a
        cloud emitter's material must be `particlecloud_` however closely an
        `effect_` shader matches its behaviour.
        """
        if self._fx_families is None:
            self._fx_families = fx_draw_families(context)

        families = self._fx_families.get(material.name)
        if not families:
            return "", frozenset()

        required = {f for f in families if f}
        if len(required) > 1 or (required and len(families) > 1):
            # One material cannot satisfy two vertex declarations. Nothing in
            # Black Ops II or in any map ported so far does this -- 0 of 487
            # stock materials and 0 of 138 on mp_area51 -- so rather than
            # invent a per-family duplicate that has never been exercised,
            # honour the emitter whose requirement is known to be fatal and
            # say plainly that the others are at risk.
            findings.emit(
                "MAT_FX_FAMILY_CONFLICT",
                Category.MATERIAL,
                Severity.WARNING,
                f"{material.name} is drawn by emitters needing different shader "
                f"families ({', '.join(sorted(f or 'effect' for f in families))}); "
                f"using {sorted(required)[0]}",
                source_asset=material.name,
                likely_cause="The source effect reuses one material across two "
                             "emitter kinds, which Black Ops II does not do.",
                suggested_fix="Split the material in two, one per emitter kind.",
                auto_repairable=False,
                detail={"families": sorted(families)},
            )
            return sorted(required)[0], frozenset()

        if required:
            return sorted(required)[0], frozenset()

        # Drawn only by emitters with no family of their own, so any shader is
        # allowed except the ones reserved to the emitters that do.
        return "", FX_RESERVED_FAMILIES

    def convert(
        self, asset: CodirMaterial, context: ConversionContext
    ) -> Result[ConvertedMaterial]:
        findings = FindingLog()
        material = asset

        resolvable = self._resolvable_images(material, context, findings)

        # Black Ops' world water, on Black Ops II's own copy of its shader (codport.convert.water).
        if self._is_world_material(material, context) and water.is_source_water(material.source_techset):
            built = water.water_material(
                material.source_path, material.game_flags, resolvable,
                (material.atlas_rows, material.atlas_columns),
            )
            if built is not None:
                techset, raw, images, notes = built
                payload = SCHEMAS[AssetType.MATERIAL].apply_defaults(raw)
                findings.emit(
                    "MAT_WORLD_WATER",
                    Category.MATERIAL,
                    Severity.INFO,
                    f"{material.name} is Black Ops world water; drawn with Black Ops II's {techset}, "
                    "which reads the same inputs by the same name hashes",
                    source_asset=material.name,
                    confidence=0.95,
                    detail={"source": material.source_techset, "techset": techset, "notes": notes},
                )
                converted = ConvertedMaterial(
                    name=material.name, techset=techset, payload=payload, images=images,
                    confidence=0.95, notes=notes,
                )
                self.techsets_used.add(techset)
                self.converted[material.name] = converted
                return Result(value=converted, findings=findings, confidence=0.95)

        techset, match, confidence = self._choose_techset(material, context, findings)
        if not techset:
            findings.emit(
                "MAT_NO_TECHSET",
                Category.MATERIAL,
                Severity.ERROR,
                f"no Black Ops II technique set could be chosen for {material.name}",
                source_asset=material.name,
                likely_cause="The BO2 database is empty or the material's behaviour "
                             "matched nothing.",
                suggested_fix="Configure a Black Ops II install in Settings so the "
                              "technique-set database can be built.",
                auto_repairable=False,
            )
            return Result(value=None, findings=findings, confidence=0.0)

        payload, images = self._build_payload(material, techset, resolvable, context)

        problems = SCHEMAS[AssetType.MATERIAL].validate(payload)
        for problem in problems:
            findings.emit(
                "MAT_SCHEMA",
                Category.MATERIAL,
                Severity.ERROR,
                f"{material.name}: {problem}",
                source_asset=material.name,
                dest_asset=material.name,
            )

        converted = ConvertedMaterial(
            name=material.name,
            techset=techset,
            payload=payload,
            images=images,
            match=match,
            confidence=confidence,
        )

        self._report_losses(material, match, converted, findings)

        self.techsets_used.add(techset)
        self.converted[material.name] = converted
        return Result(value=converted, findings=findings, confidence=confidence)

    # ---- technique set ---------------------------------------------------

    def _choose_techset(
        self, material: CodirMaterial, context: ConversionContext, findings: FindingLog
    ) -> tuple[str, TechsetMatch | None, float]:
        # 1. An explicit project override is absolute.
        override = context.config.material_mappings.get(material.name)
        if override:
            return override, None, 1.0

        db = self.matcher.db

        lens = scope_lens_techset(material, db)
        if lens:
            return lens, None, 0.9

        # The geometry that draws a material decides its shader family, and no
        # amount of behavioural similarity overrides that. Resolved up front so
        # every step below is filtered through it.
        fx_family, fx_forbidden = self._fx_draw_constraint(material, context, findings)
        # A distortion is a distortion at every step (_distortion_agrees): the behaviour ranking took Black Ops'
        # `gfx_fxt_fx_distortion_water` for a tinted water sprite (`effect_5f6f0490`), and the V-R11's muzzle and
        # impact painted their distortion colour as a blue cloud (v173). Only when the emitter does not already
        # demand a family of its own.
        if material.source_techset and not fx_family:
            if "distortion" in material.source_techset.lower():
                fx_family = "distortion"
            else:
                fx_forbidden = frozenset(fx_forbidden) | {"distortion"}
        # Off the world, the geometry has no vertex lighting or lightmap coordinates, so the
        # families whose shaders read them are ruled out at every step, not only in the
        # ranking below: a stock-name match or a passthrough can land there just as well.
        # See NON_WORLD_FORBIDDEN_FAMILIES for the measurement and the load-time abort.
        geometry_forbidden = (
            frozenset() if self._is_world_material(material, context) else NON_WORLD_FORBIDDEN_FAMILIES
        )
        # A world or model surface is never drawn by a screen-space shader (the sea as lens water).
        if material.name.startswith(("wc/", "mc/")) or self._is_world_material(material, context):
            geometry_forbidden = geometry_forbidden | SCREEN_ONLY_FAMILIES

        def allowed(techset: str) -> bool:
            family = techset_family(techset)
            if family in geometry_forbidden:
                return False
            if fx_family:
                return family == fx_family
            return family not in fx_forbidden

        # 2. A material the world draws with needs a world shader. Black Ops II
        #    splits these families -- `wpc_` for BSP surfaces, `mc_` for models --
        #    where Black Ops does not, so a source world material arrives carrying
        #    a model technique set. Handing that to a world surface costs the
        #    surface its colour map and the map renders as untextured geometry,
        #    which is why this is decided before the passthrough below.
        if self._is_world_material(material, context) and material.source_techset:
            world_techset, exact = self._world_counterpart(
                material.source_techset, decal=self._is_source_decal(material)
            )
            if (
                world_techset
                and world_techset != material.source_techset
                and allowed(world_techset)
            ):
                # A reduced match drops an optional shader input, so it is a real
                # if small loss and should not claim the confidence of an exact one.
                confidence = 0.95 if exact else 0.80
                how = "matching" if exact else "nearest"
                findings.emit(
                    "MAT_WORLD_TECHSET",
                    Category.MATERIAL,
                    Severity.INFO,
                    f"{material.name} is drawn by the world; using the {how} world "
                    f"shader {world_techset} in place of {material.source_techset}",
                    source_asset=material.name,
                    confidence=confidence,
                    detail={
                        "source": material.source_techset,
                        "world": world_techset,
                        "exact": exact,
                    },
                )
                return world_techset, None, confidence

        # 3. A stock BO2 material of the same name is an exact answer for the
        #    technique set. This does not mean we can reference BO2's material
        #    -- we still build our own -- so linkability is not required here.
        #    It is only an answer if our emitter draws it the way BO2's does:
        #    the same name in the two games can still be a cloud here and a
        #    sprite there, and then BO2's choice is wrong for our geometry.
        stock = db.stock_materials.get(material.name)
        if (stock and allowed(stock) and self._blend_agrees(material, stock, db)
                and self._distortion_agrees(material, stock)):
            findings.emit(
                "MAT_STOCK_MATCH",
                Category.MATERIAL,
                Severity.INFO,
                f"{material.name} exists in Black Ops II; using its technique set",
                source_asset=material.name,
                confidence=0.99,
                detail={"techset": stock},
            )
            return stock, None, 0.99

        # 3a. Black Ops' own choice, learned from the materials Black Ops II kept: its Ray Gun, Monkey
        #     Bomb and Bowie knife come from Black Ops, and Treyarch drew them with the hero-lit
        #     `mc_lit_sm_r0c0n0s0_7426e277`. Every other material on the same Black Ops technique set
        #     (the M1911 and the rest of Black Ops' guns, `..._wpn_clrdtl_hero`) takes the same one;
        #     ranked by behaviour they landed on the attachments' variant, which has no hero light
        #     and drew the M1911 black (v83-v88).
        learned = self._learned_techset(material, context)
        if learned and allowed(learned):
            findings.emit(
                "MAT_LEARNED_TECHSET",
                Category.MATERIAL,
                Severity.INFO,
                f"{material.name}: {material.source_techset} is drawn with {learned}, as Black Ops II "
                "draws the materials it kept from Black Ops with that technique set",
                source_asset=material.name,
                confidence=0.97,
                detail={"source": material.source_techset, "techset": learned},
            )
            return learned, None, 0.97

        # 3b. Black Ops' plain `2d` technique set -- HUD icons, reticles, scope overlays -- is Black
        #     Ops II's `trivial_9z33feqw`: Black Ops II draws all 10 of its scope overlays, all 10
        #     reticles and 380 of its `hud_` materials with it, and so did the 29 Black Ops `2d`
        #     materials whose names Black Ops II shares (step 3). Ranked by behaviour, the other 37
        #     landed on `sw4_2d_anim_icon` (zombie_coast v73: weapon icons, the Scavenger's
        #     indicator and the Dragunov's scope drew wrong).
        if material.source_techset == SOURCE_2D_TECHSET and allowed(PLAIN_2D_TECHSET):
            return PLAIN_2D_TECHSET, None, 0.97

        # 4. The source techset may exist in BO2 unchanged. Same-engine ports
        #    and shared shader families both land here.
        if (
            material.source_techset
            and db.has_techset(material.source_techset)
            and allowed(material.source_techset)
        ):
            return material.source_techset, None, 0.97

        # 5. Otherwise, rank by behaviour -- within the families the draw path
        #    permits.
        match = self.matcher.match(
            material.signature(),
            source_techset=material.source_techset,
            family=fx_family,
            exclude_families=fx_forbidden | geometry_forbidden,
        )
        # 5a. A model material the ranking sent to a 2D technique set is drawn unlit and flat (zombie_coast
        #     v93: Gellar's hair and the reflex sight's dot on `trivial_9z33feqw`). Black Ops' model
        #     technique sets spell their inputs as Black Ops II's do -- mc_l_sm_b0c0n0_hero is
        #     mc_lit_sm_b0c0n0_<hash> -- so the lit set with the same inputs, the one stock materials use
        #     most, is taken; Black Ops' reflex sight is Black Ops II's unlit additive model set.
        if material.name.startswith("mc/") and match.techset and not match.techset.startswith("mc_"):
            from codport.bo2.techsets import behaviour_compatible

            named = self._model_counterpart(material.source_techset or "", db, material.state.blend)
            # Only where the counterpart behaves as the source did: World at War's model effect set
            # `mc_effect_nofog` matched the unlit view model set, and the audit refused it (Five Nights,
            # 2026-10-04); the ranking's effect set was the right answer.
            if named and allowed(named) and (
                not material.source_techset or behaviour_compatible(material.source_techset, named)
            ):
                findings.emit(
                    "MAT_MODEL_TECHSET",
                    Category.MATERIAL,
                    Severity.INFO,
                    f"{material.name}: {material.source_techset} is drawn with {named}, the Black Ops II "
                    f"model technique set with the same inputs (ranking chose {match.techset})",
                    source_asset=material.name,
                    confidence=0.9,
                    detail={"source": material.source_techset, "techset": named, "ranked": match.techset},
                )
                return named, None, 0.9
        if fx_family and match.techset:
            findings.emit(
                "MAT_FX_DRAW_FAMILY",
                Category.MATERIAL,
                Severity.INFO,
                f"{material.name} is drawn by a {fx_family} emitter; chose "
                f"{match.techset} from that family",
                source_asset=material.name,
                confidence=match.score,
                detail={"family": fx_family, "techset": match.techset},
            )
        return match.techset, match, match.score

    @staticmethod
    def _blend_agrees(material: CodirMaterial, techset: str, db: Any) -> bool:
        """
        Does `techset` blend the way the source material does? A technique set brings its own render
        state, so a same-named Black Ops II material is no answer when it blends otherwise: Black Ops'
        `gfx_fxt_light_glow_z300` is additive, Black Ops II's is alpha-blended, and Black Ops' glow
        texture -- opaque to its edges, its shape in colour -- drew as a square (v108).
        """
        from codport.codir.material import classify_blend

        blend = material.state.blend
        if blend in (BlendMode.OPAQUE, BlendMode.ALPHA_TEST, BlendMode.UNKNOWN):
            return True
        profile = (getattr(db, "techsets", None) or {}).get(techset)
        bits = getattr(profile, "state_bits", None) or []
        if not bits:
            return True
        first = bits[0]
        theirs = classify_blend(first.get("srcBlendRgb", ""), first.get("dstBlendRgb", ""),
                                first.get("blendOpRgb", ""), first.get("alphaTest", ""))
        return theirs is blend or theirs in (BlendMode.OPAQUE, BlendMode.ALPHA_TEST)

    @staticmethod
    def _distortion_agrees(material: CodirMaterial, techset: str) -> bool:
        """
        Is `techset` a distortion exactly when the source material is one? A distortion draws the scene
        behind it displaced, its vertex colour a mid-grey strength; any other effect shader draws its
        colour. Black Ops' `gfx_fxt_fx_distortion_water` is a distortion and Black Ops II's of that name
        a tinted sprite (`effect_5f6f0490`), so the V-R11's and the Wunderwaffe's muzzle and impact
        painted their distortion colour, (0, 0, 255), as a blue cloud (v173).
        """
        if not material.source_techset:
            return True
        source = "distortion" in material.source_techset.lower()
        return source == techset.lower().startswith("distortion")

    @staticmethod
    def _model_counterpart(source_techset: str, db: Any, blend: Any = None) -> str | None:
        """Black Ops II's lit model technique set with the inputs `source_techset` names, or None."""
        import collections
        import re

        if source_techset == "mc_reflexsight":
            return REFLEX_TECHSET
        # Black Ops' unlit model effects -- the scope crosshairs (`mc_effect_hero`, `mc_effect_adszscale`),
        # the LAW's reticle -- ranked onto a particle technique set, which no Black Ops II model
        # material uses. Black Ops II draws its ACOG crosshair with its unlit viewmodel set; an additive
        # one takes its unlit additive model set.
        if source_techset.startswith("mc_effect"):
            if blend is BlendMode.ADD:
                return "mc_unlit_add_ww82zw88"
            return "mc_sw4_3d_viewmodel_unlit_8216051u"
        m = re.match(r"^mc_l_sm_((?:[a-z]\d)+)(?:_|$)", source_techset)
        if not m:
            return None
        prefix = f"mc_lit_sm_{m.group(1)}_"
        used = collections.Counter(t for t in db.stock_materials.values() if t.startswith(prefix))
        if used:
            return used.most_common(1)[0][0]
        known = sorted(t for t in (getattr(db, "techsets", None) or {}) if t.startswith(prefix))
        return known[0] if known else None

    # ---- payload ---------------------------------------------------------

    @staticmethod
    def _archived_images(context: ConversionContext) -> set[str]:
        """Lower-case names of every image in the source game's loose archives, read once."""
        scratch = getattr(context, "scratch", None)
        if scratch is None:
            return set()
        cached = scratch.get("archived_image_names")
        if cached is not None:
            return cached
        import zipfile

        from codport.convert.map_shell import source_archives

        names: set[str] = set()
        try:
            archives = source_archives(context)
        except Exception:
            archives = []
        for archive in archives:
            try:
                with zipfile.ZipFile(archive) as zf:
                    for entry in zf.namelist():
                        low = entry.lower()
                        if low.startswith("images/") and low.endswith(".iwi"):
                            names.add(low[len("images/"):-len(".iwi")])
            except (zipfile.BadZipFile, OSError):
                continue
        scratch["archived_image_names"] = names
        return names

    def _resolvable_images(
        self,
        material: CodirMaterial,
        context: ConversionContext,
        findings: FindingLog,
    ) -> set[str]:
        """
        Which of this material's images will actually exist at link time.

        The linker refuses a material that binds an image it cannot find, and
        it stops at the first such failure -- so discovering these one build at
        a time would take one whole link per broken material. Checking up front
        lets a map with dozens of them converge in a single pass.

        An image counts as resolvable if we converted it, if Black Ops II ships
        it, or if it is engine-generated (`$`-prefixed), which the loaded game
        fastfiles supply.
        """
        database = context.bo2db
        stock = database.stock_images if database else set()

        # Prefer what the image converter actually produced. Falling back to
        # the ingested set would count textures that were extracted but failed
        # to convert, and those are exactly the ones that break the link.
        image_converter = context.scratch.get("image_converter")
        if image_converter is not None:
            available = set(image_converter.converted)
        else:
            package = context.package
            available = set(package.images) if package else set()

        # Black Ops keeps many images' pixels in its loose `main/*.iwd` archives, not in the map's
        # fastfile. Those are recovered before the first link (`texture_closure`), so a binding
        # to one is kept here. Dropping it made 59 of zombie_coast's materials blank -- every
        # perk machine among them (2026-09-18).
        archived = self._archived_images(context)

        resolvable: set[str] = set()
        dropped: list[str] = []

        for binding in material.textures:
            name = binding.image
            if not name:
                continue
            if name.startswith("$") or name in available or name in stock or name.lower() in archived:
                resolvable.add(name)
            else:
                dropped.append(name)

        if dropped:
            findings.emit(
                "MAT_TEXTURE_DROPPED",
                Category.MATERIAL,
                Severity.WARNING,
                f"{material.name}: {len(dropped)} texture binding(s) removed because "
                "the images are not available",
                source_asset=material.name,
                likely_cause=(
                    "The textures were not extracted from the source and Black Ops II "
                    "has no image of the same name."
                ),
                suggested_fix=(
                    "The binding is dropped so the material still loads. Supply the "
                    "textures and re-convert to restore them."
                ),
                auto_repairable=False,
                confidence=0.6,
                detail={"images": dropped},
            )

        return resolvable

    def _build_payload(
        self,
        material: CodirMaterial,
        techset: str,
        resolvable: set[str],
        context: ConversionContext,
    ) -> tuple[dict[str, Any], list[str]]:
        state = dict(BLEND_STATE.get(material.state.blend, BLEND_STATE[BlendMode.OPAQUE]))
        state.update(
            {
                "blendOpAlpha": "disabled",
                "srcBlendAlpha": "one",
                "dstBlendAlpha": "zero",
                "colorWriteRgb": True,
                "colorWriteAlpha": material.state.blend is not BlendMode.OPAQUE,
                "cullFace": "none" if material.state.two_sided else "back",
                "depthTest": material.state.depth_test or "less_equal",
                "polygonOffset": material.state.polygon_offset or "offset0",
                "polymodeLine": False,
            }
        )
        # A source alpha test is preserved exactly; it is the one render-state
        # value where an approximation visibly changes the silhouette.
        if material.state.alpha_test not in ("", "disabled"):
            state["alphaTest"] = material.state.alpha_test

        textures: list[dict[str, Any]] = []
        images: list[str] = []
        used_slots: set[str] = set()

        for binding in self._bindings_best_first(material):
            slot = SEMANTIC_TO_SLOT.get(binding.semantic)
            if slot is None or not binding.image:
                continue
            if binding.image not in resolvable:
                # Binding an image the linker cannot find fails the whole
                # material, so the slot is left unbound instead.
                continue
            if slot in used_slots:
                # BO2 binds one texture per slot. A second colour map would
                # silently replace the first, so it is dropped and reported.
                continue
            used_slots.add(slot)
            textures.append(
                {
                    "name": slot,
                    "semantic": slot,
                    "image": binding.image,
                    "isMatureContent": False,
                    "samplerState": {
                        "clampU": binding.clamp_u,
                        "clampV": binding.clamp_v,
                        "clampW": False,
                        "filter": binding.filter or "aniso2x",
                        "mipMap": binding.mip_map or "linear",
                    },
                }
            )
            images.append(binding.image)

        state_bits, state_bits_entry = self._render_state_for(techset, state, context)
        state_bits = source_blend(state_bits, material.state)

        database = context.bo2db
        profile = database.techsets.get(techset) if database else None

        # The shader decides which texture slots exist, and it looks each one
        # up by a hash of its name. Emitting the set the *source* material
        # happened to have leaves the shader searching for a slot that is not
        # there -- and `MaterialTextureDef` entries are scanned with no bounds
        # check, so the search runs off the end of the table and the game dies
        # the first time the material is drawn.
        textures = self._conform_to_slots(textures, profile, material)
        state_flags = profile.state_flags if profile and profile.state_flags is not None else 0

        # Shader constants belong to the technique set, exactly like the state
        # bits above. 207 of Black Ops II's 265 technique sets carry them on
        # every material that uses them and none carry them on only some, so an
        # empty list is not "no tint": the engine looks the constant up by name
        # hash, walking 32-byte entries with no bounds check, and an absent one
        # runs the search off the end of the table. That is an access violation
        # the first time something using the material is drawn -- long after
        # the map has loaded, which is what makes it hard to place.
        constants = [dict(c) for c in profile.constants] if profile else []
        region = self._camera_region_for(techset, profile, material)

        payload = SCHEMAS[AssetType.MATERIAL].apply_defaults(
            {
                "techniqueSet": techset,
                "constants": constants,
                "textures": textures,
                "cameraRegion": region,
                "sortKey": self._sort_key_for(profile, material, region),
                "stateBits": state_bits,
                "stateBitsEntry": state_bits_entry,
                "stateFlags": state_flags,
                "gameFlags": material.game_flags,
                # Surface contents and flags carry surface type and collision
                # behaviour. The source rarely states them in a form that
                # transfers, so the technique set's own value is used -- a
                # skybox needs contents 4 and surfaceFlags 393264, and the
                # constants 1 and 0 make it a black void.
                **(
                    {"contents": profile.dominant_contents()}
                    if profile and profile.dominant_contents() is not None
                    else {}
                ),
                **(
                    {"surfaceFlags": profile.dominant_surface_flags()}
                    if profile and profile.dominant_surface_flags() is not None
                    else {}
                ),
                "textureAtlas": {
                    "rows": material.atlas_rows,
                    "columns": material.atlas_columns,
                },
            }
        )
        if techset == REFLEX_TECHSET and material.source_techset == "mc_reflexsight":
            images = self._reflex_payload(payload, material, resolvable) or images
        return payload, images

    @staticmethod
    def _reflex_payload(payload: dict[str, Any], material: CodirMaterial, resolvable: set[str]) -> list[str]:
        """
        Black Ops' reflex sight on Black Ops II's dynamic reticle.

        Black Ops' `mc_reflexsight` projects its colour map along the view direction in the lens's
        tangent frame -- `0.5 + dot(frame, view) * detailScale` -- so the dot sits at infinity, and
        draws it red. Black Ops II's `mc_sw4_3d_reticle_dynamic` projects `Color_Map` the same way by
        `Color_Map_Scale` and draws its red channel in `Reticle_Color`. Drawn as a plain additive
        texture on the lens (to v105), the dot was never where the eye looked: the Pack-a-Punched
        sights showed only the glass. The glow and noise Black Ops lacks are switched off.
        """
        by_name = {(b.slot_name or str(b.semantic)).lower(): b for b in material.textures}
        dot = by_name.get("colormap")
        if dot is None or not dot.image or dot.image not in resolvable:
            return []
        # Half Black Ops' scale, so the dot is twice the size: at Black Ops' own it was a pin-prick on
        # Black Ops II's reticle, hard to find against the lens on some guns (v108).
        scale = (material.constants.get("detailScale") or [8.0])[0] * 0.5
        textures = []
        for tex in payload["textures"]:
            tex = dict(tex)
            if tex["name"] == "Color_Map":
                tex["image"] = dot.image
                tex["samplerState"] = dict(tex["samplerState"], clampU=True, clampV=True, clampW=True)
            textures.append(tex)
        payload["textures"] = textures
        # Black Ops' colour for a full dot: (1.2 - 0.16, 0.32, 0.32) * 1.5.
        wanted = {"Color_Map_Scale": [scale, 0.0, 0.0, 1.0], "Reticle_Color": [1.56, 0.48, 0.48, 1.0],
                  "Glow_Color": [0.0, 0.0, 0.0, 1.0], "Color_Map_Noise": [0.0, 0.0, 0.0, 1.0],
                  "Background": [0.0, 0.0, 0.0, 1.0]}
        payload["constants"] = [dict(c, literal=wanted[c["name"]]) if c.get("name") in wanted else c
                                for c in payload["constants"]]
        return [t["image"] for t in textures if not t["image"].startswith("$")]

    #: What Black Ops II binds to a slot it has no artwork for. Read off the
    #: game's own materials: `$identitynormalmap` fills 47 normal-map slots,
    #: `$white` and `$black` fill colour ones. These are engine built-ins, so
    #: they always resolve and never need shipping.
    SLOT_FILLERS: dict[str, str] = {
        "normalmap": "$identitynormalmap",
        "specularmap": "$black",
        "detailmap": "$white",
        "colordetailmap": "$white",
    }
    DEFAULT_FILLER: str = "$white"

    @staticmethod
    def _bindings_best_first(material: CodirMaterial) -> list[Any]:
        """
        The material's texture bindings, ordered so the right image claims each slot first.

        One texture binds per slot and the first to arrive wins, so order decides. Source order
        is not good enough when the reader could not name the slots. Measured on zombie_coast:
        Black Ops' two-layer `mc_sw4_3d_dual_auto_blend` materials -- the iceberg, the ice
        rocks and chunks, the containers, the lifeboat, 19 in all -- bind nine images with no
        slot names, and the reader labelled seven of them colour, including the snow overlay's
        gloss map `snow_cliff_4_g`, a spec map, and a placeholder called `sw4`. The gloss map
        came first, so every one of those surfaces was drawn with it as its colour: the green
        speckle on the rock and ice. The iceberg's real colour map, `p_zom_iceberg_c`, was
        sixth.

        Within the bindings that share a slot, prefer in order: an image whose filename does
        not contradict the label (`_g` is not colour); one whose filename confirms it (`_c` is);
        and one belonging to the material itself (`p_zom_iceberg_c` for `mtl_p_zom_iceberg`)
        over another layer's. Nothing is relabelled or dropped here -- a colour-labelled gloss
        map still binds as colour if it is the only candidate -- so a material the reader got
        right comes out exactly as before.
        """
        from codport.plugins.assetdump import semantic_from_filename

        stem = material.name.rsplit("/", 1)[-1].lower()
        if stem.startswith("mtl_"):
            stem = stem[4:]

        colourish = {Semantic.COLOR, Semantic.EMISSIVE}

        # A slot the source names outright (`colorMap`) beats one the reader only guessed from an
        # unnamed hash (`color15Map`): Black Ops' `_wpn_clrdtl` weapon sets bind their packed
        # reveal/occlusion map there, and the Porter's X2 (`mtl_ray_gun_p`, where it is a real image
        # rather than `$white`) was drawn with it as its colour (v105).
        def named_slot(binding: Any) -> bool:
            return (binding.slot_name or "").lower() == SEMANTIC_TO_SLOT.get(binding.semantic, "").lower()

        def rank(indexed: tuple[int, Any]) -> tuple[int, int, int, int, int]:
            position, binding = indexed
            image = (binding.image or "").lower()
            named = semantic_from_filename(image)
            agrees = named is binding.semantic or (
                binding.semantic in colourish and named is Semantic.COLOR
            )
            contradicts = named is not Semantic.UNKNOWN and not agrees
            own = bool(stem) and stem in image
            return (0 if named_slot(binding) else 1, 1 if contradicts else 0, 0 if agrees else 1,
                    0 if own else 1, position)

        return [b for _, b in sorted(enumerate(material.textures), key=rank)]

    @staticmethod
    def _is_primary_slot(slot: str, profile: Any, required: list[str]) -> bool:
        """
        Whether a differently-named slot is the shader's main diffuse, normal or specular input.

        Only those may take a source texture by semantic. A shader can type several slots as
        `colorMap` that are nothing of the kind: Black Ops II's cage-light shader binds
        `Vignette`, `LineMap`, `MaskMap` and `LookupMap`, and its hair shader a `Mask`, all with
        that semantic. Filling those with the object's colour map was tried on zombie_coast and
        put lamp and hair textures where a gradient or mask belongs; `$white` is the neutral
        value for them and is left alone.

        The slot's semantic must be one the game actually recorded for it -- `semantic_for`
        defaults to `colorMap` for an unknown slot, and trusting that default would put a colour
        map into a normal-map slot. Then:

        * colour -- a slot named for diffuse (`Diffuse_Map`, `radiantDiffuseMap`), or the only
          colour-typed slot the shader has (`mc_sw4_3d_unlit_1layer`'s `Layer1Map`);
        * normal -- a slot named for normals that is not a detail normal;
        * specular -- a slot named for specular or gloss.
        """
        semantics = getattr(profile, "slot_semantics", {}) or {}
        if slot not in semantics:
            return False
        semantic = str(semantics[slot]).lower()
        name = slot.lower()

        if semantic == "colormap":
            # `radiantDiffuseMap` is the level editor's preview (Black Ops II binds
            # `sw_radiant_default` there). Taken for the colour where the shader has its own
            # `Color_Map`, it left that white: the AUG's and the LAW's sights drew as white discs
            # (v108). Only a shader with no colour slot of its own (the eye cornea) keeps it.
            def own_colour(s: str) -> bool:
                low = s.lower()
                return "radiant" not in low and ("diffuse" in low or low.replace("_", "") == "colormap")

            if "radiant" in name:
                return not any(own_colour(s) for s in required)
            if own_colour(slot):
                return True
            colour_slots = [s for s in required if str(semantics.get(s, "")).lower() == "colormap"]
            return colour_slots == [slot]
        if semantic == "normalmap":
            return "normal" in name and "detail" not in name
        if semantic == "specularmap":
            return "spec" in name or "gloss" in name
        return False

    def _conform_to_slots(
        self, textures: list[dict[str, Any]], profile: Any, material: Any
    ) -> list[dict[str, Any]]:
        """
        Emit exactly the texture slots the technique set's shader binds.

        Three things have to happen, and only the first is obvious:

        * a slot the source provided and the shader wants is kept,
        * a slot the shader does not have is dropped -- it is dead weight, and
          its name may collide with nothing the shader ever asks for,
        * **a slot the shader wants and the source lacks is filled** with the
          engine built-in Black Ops II uses for exactly that purpose. This is
          the one that matters: the lookup is an unbounded scan, so an absent
          slot is an access violation rather than an untextured surface.

        With no profile for the technique set there is nothing to conform to,
        and the bindings are left as they are.
        """
        required = profile.required_slots() if profile else []
        if not required:
            return textures

        by_slot = {t["name"].lower(): t for t in textures}
        # The source bindings are named after their semantic (`colorMap`, `normalMap`), and a
        # shader can call the same semantic something else. Black Ops II's
        # `mc_sw4_3d_unlit_1layer` has one slot, `Layer1Map`, whose semantic is `colorMap`.
        # Matching by slot name alone found nothing there and filled it with `$white`, so
        # zombie_coast's glass -- `mtl_glass_v2_orange_on`, source `colorMap =
        # glass_v2_orange_on_c` -- was drawn as a flat block. A slot with no name match takes
        # the source texture with the same semantic before it is ever given a filler.
        by_semantic: dict[str, dict[str, Any]] = {}
        for t in textures:
            by_semantic.setdefault(str(t.get("semantic", t["name"])).lower(), t)
        conformed: list[dict[str, Any]] = []

        for slot in required:
            # The semantic is an engine enum, not the slot name. Black Ops II
            # pairs `colorDetailMap` with `color10Map` and `radiantDiffuseMap`
            # with `colorMap`; writing the slot name into it invents a value
            # the engine has no case for.
            semantic = profile.semantic_for(slot, "colorMap")

            existing = by_slot.get(slot.lower())
            if existing is None and self._is_primary_slot(slot, profile, required):
                existing = by_semantic.get(str(semantic).lower())
            if existing is not None:
                conformed.append({**existing, "name": slot, "semantic": semantic})
                continue
            filler = self.SLOT_FILLERS.get(slot.lower(), self.DEFAULT_FILLER)
            conformed.append(
                {
                    "name": slot,
                    "semantic": semantic,
                    "image": filler,
                    "isMatureContent": False,
                    "samplerState": {
                        "clampU": False,
                        "clampV": False,
                        "clampW": False,
                        "filter": "aniso2x",
                        "mipMap": "linear",
                    },
                }
            )
        return conformed

    def _render_state_for(
        self, techset: str, synthesised: dict[str, Any], context: ConversionContext
    ) -> tuple[list[dict[str, Any]], list[int]]:
        """
        Produce the stateBits array and its index table for this technique set.

        **The technique set owns these, not the material.** 140 of Black Ops
        II's 141 technique sets have exactly one stateBitsEntry pattern across
        every stock material that uses them, so the correct values are learned
        from the game rather than synthesised.

        Getting this wrong is not cosmetic. `-1` in the index table means "this
        technique type does not exist in this shader"; writing zeros instead
        claims all 36 exist and share stateBits[0]. The engine then builds draw
        calls for techniques the shader does not have and Direct3D rejects them
        with E_INVALIDARG (0x80070057) the instant the fastfile loads -- which
        is exactly what happened to the first mp_area51 build.
        """
        database = context.bo2db
        profile = database.techsets.get(techset) if database else None

        if profile is not None and profile.state_bits_entry and profile.state_bits:
            entry = list(profile.state_bits_entry)
            bits = [dict(b) for b in profile.state_bits]

            # An index pointing past the end of the array is an out-of-bounds
            # read in the engine. Learned pairs are self-consistent, but never
            # emit one that is not.
            if max(entry) < len(bits):
                return bits, entry

        # No template for this set: borrow the pair from the nearest stock set of the same family. The
        # synthesised fallback below marks only the unlit technique, and `wpc_unlitdecalblend_add_j26wq580`
        # -- which no stock material uses -- then sat in emissiveTrans with no emissive technique:
        # mp_area51 v26, mp_nuked v27 and mp_kowloon v2 each quit in game the moment it drew. Every stock
        # unlit decal set shares one pattern (unlit and emissive both present), so a sibling's pair is
        # the set's own shape.
        if database is not None:
            borrowed = self._family_render_state(techset, database)
            if borrowed is not None:
                return borrowed

        # No template and no sibling: fall back to one synthesised state, referenced only by
        # the technique index Black Ops II uses for a plain material, with every
        # other technique explicitly absent.
        entry = [-1] * T6_STATE_BITS_ENTRY_COUNT
        entry[T6_DEFAULT_TECHNIQUE_INDEX] = 0
        return [synthesised], entry

    @staticmethod
    def _family_render_state(techset: str, database: Any) -> tuple[list[dict[str, Any]], list[int]] | None:
        """The stateBits pair of the stock technique set nearest in name: same base, then same family."""
        import re

        def base_of(name: str) -> str:
            return re.sub(r"_[0-9a-z]{7,8}$", "", name)

        base = base_of(techset)
        family = base.split("_", 1)[1] if "_" in base else base
        candidates = []
        for name, profile in (getattr(database, "techsets", None) or {}).items():
            entry = getattr(profile, "state_bits_entry", None)
            bits = getattr(profile, "state_bits", None)
            if name == techset or not entry or not bits or max(entry) >= len(bits):
                continue
            other = base_of(name)
            if other == base:
                rank = 0
            elif (other.split("_", 1)[1] if "_" in other else other) == family:
                rank = 1
            else:
                continue
            candidates.append((rank, -int(getattr(profile, "usage", 0) or 0), name, profile))
        if not candidates:
            return None
        profile = min(candidates, key=lambda c: c[:3])[3]
        return [dict(b) for b in profile.state_bits], list(profile.state_bits_entry)

    # ---- reporting -------------------------------------------------------

    def _report_losses(
        self,
        material: CodirMaterial,
        match: TechsetMatch | None,
        converted: ConvertedMaterial,
        findings: FindingLog,
    ) -> None:
        if match is None:
            return

        if match.score < POOR_MATCH_THRESHOLD:
            findings.emit(
                "MAT_POOR_TECHSET_MATCH",
                Category.MATERIAL,
                Severity.WARNING,
                f"{material.name}: best Black Ops II technique set scores only "
                f"{match.score * 100:.0f}%",
                source_asset=material.name,
                dest_asset=converted.techset,
                likely_cause="; ".join(match.reasons) or "behaviour has no close equivalent",
                suggested_fix="Pick a different technique set on the Material "
                              "Converter page, or add a material mapping override.",
                confidence=match.score,
                auto_repairable=False,
                detail={
                    "chosen": match.techset,
                    "alternatives": [a.value for a in match.alternatives],
                },
            )

        if match.missing_semantics:
            names = ", ".join(str(s) for s in match.missing_semantics)
            converted.notes.append(f"BO2 techset expects {names}, which the source lacks")
            findings.emit(
                "MAT_MISSING_SEMANTIC",
                Category.MATERIAL,
                Severity.WARNING,
                f"{material.name}: Black Ops II technique set samples {names}, "
                "which this material does not provide",
                source_asset=material.name,
                dest_asset=converted.techset,
                likely_cause="The chosen technique set binds more texture slots "
                             "than the source material had.",
                suggested_fix="Supply a substitute texture for the missing slot, or "
                              "choose a technique set that does not sample it.",
                auto_repairable=True,
                confidence=match.score,
                detail={"missing": [str(s) for s in match.missing_semantics]},
            )

        if match.dropped_semantics:
            names = ", ".join(str(s) for s in match.dropped_semantics)
            converted.notes.append(f"source textures not bound by the BO2 techset: {names}")
            findings.emit(
                "MAT_DROPPED_SEMANTIC",
                Category.MATERIAL,
                Severity.NOTE,
                f"{material.name}: {names} has no slot on the chosen technique set "
                "and will not be sampled",
                source_asset=material.name,
                dest_asset=converted.techset,
                confidence=match.score,
            )


def write_material(converted: ConvertedMaterial, zone_raw: Path) -> Path:
    """Write one BO2 material into the zone project."""
    import json

    directory = zone_raw / "materials"
    directory.mkdir(parents=True, exist_ok=True)
    # Material names can carry a folder prefix such as "mc/foo".
    path = directory / f"{converted.name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(converted.payload, indent=4), encoding="utf-8")
    return path


#: Black Ops II's surface type field in a material's `surfaceFlags` (bits 20-25).
SURFACE_TYPE_SHIFT = 20
SURFACE_TYPE_MASK = 0x3F << SURFACE_TYPE_SHIFT


def carry_surface_type(payload: dict, source_type_bits: int) -> None:
    """
    The source material's surface type on the converted one.

    Black Ops states a material's surface as one bit of `surfaceTypeBits` (concrete 1 << 4, metal 1 << 12, wood
    1 << 20, snow 1 << 18); Black Ops II keeps the same bit and puts its index + 1 in surfaceFlags bits 20-25
    (stock concrete: bits 16, type 5). The port took the technique set's most common surfaceFlags and no bits:
    zombie_coast's concrete and wood floors were metal, its snow flesh, and every world material had no surface
    bits (v176). The technique set's other flag bits (sky, no-draw, ...) are kept.
    """
    if source_type_bits <= 0 or source_type_bits & (source_type_bits - 1):
        return  # none, or not one surface
    index = source_type_bits.bit_length() - 1
    payload["surfaceTypeBits"] = source_type_bits
    flags = int(payload.get("surfaceFlags") or 0) & ~SURFACE_TYPE_MASK
    payload["surfaceFlags"] = flags | ((index + 1) << SURFACE_TYPE_SHIFT)
