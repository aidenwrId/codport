"""
Technique-set matching.

This is the step the spec describes as:

    SOURCE SHADER -> behaviour analysis -> BO2 shader candidate ranking
                  -> parameter translation -> visual compatibility score

A source material's technique-set name is untranslatable. What the matcher does
instead is compare *behaviour*: the texture semantics that are bound, how the
surface blends, whether it is two-sided, whether it is a decal, and what kind
of thing it is painted on. Every BO2 technique set in the database has those
same properties, measured from the stock materials that use it.

Scoring is deliberately asymmetric, because the two failure directions are not
equally bad:

    A BO2 techset that samples a texture the source does not provide reads
    uninitialised data and renders visibly wrong. Heavily penalised.

    A source texture with no slot on the BO2 techset is simply not sampled.
    The surface loses detail but still looks like itself. Mildly penalised.

The result is a ranked list with reasons, and a confidence that feeds the
material dimension of the fidelity report. When the best candidate is poor, the
matcher says so rather than silently picking it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from codport.bo2.db import Bo2Database, TechsetProfile
from codport.codir.fx import ElementType
from codport.codir.material import (
    BlendMode,
    MaterialSignature,
    Semantic,
    SurfaceClass,
)
from codport.core.confidence import Scored, clamp, rank

#: Semantics whose absence actually changes how a surface looks.
_CORE_SEMANTICS: frozenset[Semantic] = frozenset(
    {Semantic.COLOR, Semantic.NORMAL, Semantic.SPECULAR}
)

#: Component weights. They sum to 1.0 before the usage prior is applied.
W_SEMANTICS = 0.46
W_BLEND = 0.24
W_SURFACE = 0.16
W_FLAGS = 0.09
W_REGION = 0.05

#: Below this, the match is reported as unreliable and a finding is raised.
POOR_MATCH_THRESHOLD = 0.55

#: No cross-engine shader substitution is ever exact, so no match may claim to
#: be. This is the ceiling on any single material's score.
MAX_SCORE = 0.95

#: Ceiling applied when the source material's texture slots could not be
#: classified. Render state alone is weak evidence and must score like it --
#: deliberately just under POOR_MATCH_THRESHOLD so these are always flagged.
NO_EVIDENCE_CEILING = 0.50

#: Maximum contribution of the name-affinity tie-breaker. Small on purpose:
#: it exists to separate candidates that behaviour scored equally, never to
#: promote one that behaviour scored worse.
MAX_NAME_AFFINITY = 0.035

#: Tokens that appear in nearly every technique-set name and therefore carry
#: no discriminating information.
_STOPWORDS: frozenset[str] = frozenset({"mc", "wc", "sc", "l", "sm", "lit", "3d", "2d", "sw4"})

#: FX element type -> the technique-set family Black Ops II draws it with.
#:
#: A material's shader family is decided by the geometry that submits it, not
#: by how the material behaves -- the same split that makes a world surface
#: need `wpc_` where a model needs `mc_`. A particle cloud is drawn from its
#: own vertex declaration, so a cloud's material must use a `particlecloud_`
#: shader. Give it an `effect_` one and the level aborts at load with
#:
#:     COM_ERROR (0): Vertex type 17 doesn't have the information used by
#:     shader pimp_shader_zfeather_66a036cf.hlsl in material <name>
#:
#: which the linker has no way to catch: the material itself is perfectly
#: well formed, it is only illegal for the geometry pointed at it.
#:
#: Measured rather than assumed. Across 589 stock Black Ops II effects from
#: common_mp, common_zm, mp_nuketown_2020 and zm_transit -- 3,688 element to
#: material bindings -- every `cloud` element draws with `particlecloud_`, and
#: no other element type ever does. The rest use `effect_`, or `distortion_`
#: for heat haze, and neither family is reserved to one element type, which is
#: why only the cloud case is named here.
FX_DRAW_FAMILY: dict[ElementType, str] = {
    ElementType.CLOUD: "particlecloud",
}

#: Families reserved to the element types above: a material drawn by any other
#: kind of emitter must not be given one. This is the other half of the same
#: measurement, and the reverse mistake fails the same way.
FX_RESERVED_FAMILIES: frozenset[str] = frozenset(FX_DRAW_FAMILY.values())

#: Families a material drawn on anything but world surfaces must never get. Model and effect
#: vertices carry position, colour, one texcoord, normal and tangent (vertex sources 0-4).
#: Measured over 815 cached stock technique sets: all 207 `mc_` sets route only those, while
#: 66 of 74 `mlv_` sets also route source 5 -- baked vertex lighting, which only stock's
#: vertex-lit `mlv/` static models carry -- and `wpc_` is the world's own family (44 of 75
#: route source 5 as lightmap UVs). Black Ops II rejects the pairing when the level loads:
#: "Vertex type 1 doesn't have the information used by shader pimp_shader_lprobe_55ebacd1.hlsl
#: in material mc/mtl_p_us_street_light_bulb_off" (staged mp_nuked, 2026-09-15).
#: The unprefixed `lit_` sets are the world's layered blends: all 269 route source 5 (and
#: 6/8/9 for their second layer); with `mlv_` ruled out, mp_area51's spinning data recorder
#: fell back to `lit_sm_r0c0n0_b1c1n1v1` and the audit blocked it. All 5 `wc_` sets route 5 too.
NON_WORLD_FORBIDDEN_FAMILIES: frozenset[str] = frozenset({"mlv", "wpc", "lit", "wc"})

#: Families that draw the screen or an internal pass, never a surface. zombie_coast's sea,
#: `wc/zom_ocean_water_dynamic`, scored best against `compositefx_watersheeting_color_distort_blur`
#: -- water running down the camera lens, the only stock technique set with "water" in its name
#: -- and rendered as a flat grey plane (2026-09-17). A world or model surface never gets these.
SCREEN_ONLY_FAMILIES: frozenset[str] = frozenset({
    "compositefx", "postfx", "cinematic", "revivefx", "flamethrowerfx", "filtersymmetric",
    "depthprepass", "shadowcaster",
    # Editor-only: `tools_` draws tool textures (clip, trigger) for the level editor, not a surface
    # the game shows. zombie_coast's 19 two-layer snow props -- icebergs, ice rocks, containers,
    # the lifeboats that block its debris -- scored best against `tools_z8z5e5q6` and were
    # invisible in game while their collision stayed (v47, 2026-09-24).
    "tools",
})


_SW4 = re.compile(r"(?:^|_)sw4_3d_(.+?)(?:_[a-z0-9]{8})?$")

#: Black Ops technique sets whose Black Ops II counterpart is a Shader Workshop set, read off what
#: Black Ops II draws the same thing with. Its reflex and holographic reticles are all
#: `mc_sw4_3d_reticle_dynamic`, which projects the reticle to infinity as Black Ops' `mc_reflexsight`
#: does; its ACOG crosshair is `mc_sw4_3d_viewmodel_unlit`, the weapon-mounted form of Black Ops'
#: `mc_effect` crosshairs (`mc_effect_hero`, `mc_effect_adszscale`: the same shader, flags apart).
SW4_COUNTERPARTS: dict[str, str] = {"mc_reflexsight": "reticle_dynamic", "mc_effect": "viewmodel_unlit"}


def _sw4_base(source_techset: str) -> str:
    name = (source_techset or "").lower()
    for suffix in ("_hero", "_adszscale"):
        name = name.removesuffix(suffix)
    return name


def sw4_shader(techset: str) -> str | None:
    """
    The Shader Workshop shader a technique set is built from, or None for an ordinary one.

    `mc_sw4_3d_char_skin_j92387z3` -> `char_skin`; Black Ops' `mc_sw4_3d_char_skin_tension`
    -> `char_skin_tension`. Both games name these one-purpose shaders the same way.
    """
    m = _SW4.search((techset or "").lower())
    return m.group(1) if m else None


def sw4_compatible(source_techset: str, candidate: str) -> bool:
    """
    May `candidate` stand in for `source_techset`?

    A Shader Workshop set is one effect -- sonar, thermal vision, the bus driver's screen,
    cornea, character skin -- and scores like any lit shader on behaviour alone, so ties went
    to them: zombie_coast v50 drew its mystery box with `char_skin` and its glow with
    `thermal_char` (the "moving" box), Deadshot's sign with `char_sonar`, Double Tap with
    `zombie_busdriver` and every head of hair with `eye_cornea`. One is allowed only for the
    same Shader Workshop shader in the source, or a variant of it (`char_skin_tension` ->
    `char_skin`, `eye_cornea_transparent` -> `eye_cornea`).
    """
    wanted = sw4_shader(candidate)
    if wanted is None:
        return True
    have = sw4_shader(source_techset)
    if have is None:
        return SW4_COUNTERPARTS.get(_sw4_base(source_techset)) == wanted

    return have == wanted or have.startswith(wanted + "_") or wanted.startswith(have + "_")


#: The other one-purpose sets Black Ops II draws surfaces with, by the token their names carry:
#: `mc_lit_sm_flag_*` waves its vertices like cloth, `mc_treecanopy*` sways in the wind and
#: `mc_objective` is the glowing objective marker. v50 gave the flag shader to the freeze-ice prop
#: and the objective one to a flare. Surveyed over all 450 learned sets (2026-09-25).
BEHAVIOUR_TOKENS: frozenset[str] = frozenset({"flag", "treecanopy", "objective"})


def _projected_decal(techset: str) -> bool:
    name = (techset or "").lower()
    return "projecteddecal" in name or "projected_decal" in name


def lighting_of(techset: str) -> str:
    """
    "lit", "unlit" or "" (says neither) from a technique-set name. Black Ops spells a lit set
    `mc_l_sm_*` / `wc_l_sm_*` / `l_sm_*`, Black Ops II `*_lit_*`; both spell unlit `*unlit*`.
    """
    tokens = _HASH_SUFFIX.sub("", (techset or "").lower()).split("_")
    if any(t.startswith("unlit") for t in tokens):
        return "unlit"
    if "lit" in tokens or ("l" in tokens and "sm" in tokens):
        return "lit"
    return ""


def behaviour_compatible(source_techset: str, candidate: str) -> bool:
    """A one-purpose candidate only for a source whose own set names the same behaviour."""
    if not sw4_compatible(source_techset, candidate):
        return False
    # A projected decal draws onto the depth behind it, not onto its own geometry. Given to an
    # ordinary blended model material (zombie_coast v64: the ice-cliff and snow-grime cards,
    # Black Ops `mc_l_sm_b0c0d0n0s0` / `mc_l_sm_b0c0n0s0`) the card drew solid black. Black Ops
    # spells its own `mc_projected_decal_lit`, Black Ops II `mc_projecteddecal`.
    if _projected_decal(candidate) and not _projected_decal(source_techset):
        return False
    # Lit stays lit and unlit stays unlit: with the projected decal refused, the same cards ranked
    # `mc_unlitdecalblend` first, which ignores the lighting and glows at night.
    have, want = lighting_of(source_techset), lighting_of(candidate)
    if have and want and have != want:
        return False
    wanted = set(_HASH_SUFFIX.sub("", candidate.lower()).split("_")) & BEHAVIOUR_TOKENS
    return wanted <= set((source_techset or "").lower().split("_"))


def techset_family(techset: str) -> str:
    """
    The family prefix of a technique-set name.

    `particlecloud_9337w7f6` -> `particlecloud`, `wpc_lit_sm_r0c0n0s0_1zzj1138`
    -> `wpc`. The family says what geometry the shader is for.
    """
    return techset.split("_", 1)[0] if techset else ""


def fx_draw_families(context: Any) -> dict[str, set[str]]:
    """
    Material name -> the technique-set families its FX emitters demand.

    An empty string in the set means an emitter that reserves no family of its
    own, so the material may use anything except the families that are
    reserved. A material absent from the result is drawn by no effect at all.

    Both representations of an effect are read, because the pipeline has two.
    The OAT plugin keeps recovered effects on the context as verbatim
    `FxPackage`s -- an effect crosses over as a byte copy of its element array,
    so folding it into CODIR's lossy emitter model would only lose fidelity --
    while a plugin that cannot decode the binary describes what it can in
    `package.effects` instead. Reading only one of the two is how this check
    would come to pass on every map while enforcing nothing.
    """
    table: dict[str, set[str]] = {}

    def record(element_type: Any, materials: Any) -> None:
        family = FX_DRAW_FAMILY.get(ElementType.parse(element_type), "")
        for name in materials or ():
            if name:
                table.setdefault(name, set()).add(family)

    scratch = getattr(context, "scratch", None) or {}
    for package in (scratch.get("fx_packages") or {}).values():
        for element in getattr(package, "elements", ()) or ():
            record(getattr(element, "type", ""), getattr(element, "materials", ()))

    codir = getattr(context, "package", None)
    for effect in (getattr(codir, "effects", None) or {}).values():
        for element in getattr(effect, "elements", ()) or ():
            record(getattr(element, "type", ""), getattr(element, "materials", ()))

    return table


@dataclass
class TechsetMatch:
    """The chosen technique set plus everything behind the choice."""

    techset: str
    score: float
    reasons: list[str] = field(default_factory=list)
    alternatives: list[Scored] = field(default_factory=list)
    missing_semantics: list[Semantic] = field(default_factory=list)
    """Slots the BO2 techset samples that the source cannot fill."""
    dropped_semantics: list[Semantic] = field(default_factory=list)
    """Source textures the BO2 techset has nowhere to bind."""
    degraded_db: bool = False

    @property
    def reliable(self) -> bool:
        return self.score >= POOR_MATCH_THRESHOLD and not self.degraded_db

    def to_dict(self) -> dict[str, Any]:
        return {
            "techset": self.techset,
            "score": round(self.score, 4),
            "percent": f"{self.score * 100:.0f}%",
            "reliable": self.reliable,
            "reasons": self.reasons,
            "missing_semantics": [str(s) for s in self.missing_semantics],
            "dropped_semantics": [str(s) for s in self.dropped_semantics],
            "alternatives": [
                {"techset": a.value, "score": round(a.score, 4), "reasons": a.reasons}
                for a in self.alternatives
            ],
            "degraded_db": self.degraded_db,
        }


#: BO2 technique-set names end in an 8-character hash, e.g.
#: `mc_unlit_replace_3j970129`. Stripping it exposes the family stem, which is
#: frequently identical to the source engine's name for the same shader family.
_HASH_SUFFIX = re.compile(r"_[a-z0-9]{8}$")


def _name_tokens(name: str) -> set[str]:
    """Meaningful tokens in a technique-set name, hash and stopwords removed."""
    if not name:
        return set()
    stem = _HASH_SUFFIX.sub("", name.strip().lower())
    return {t for t in re.split(r"[^a-z0-9]+", stem) if t and t not in _STOPWORDS and len(t) > 1}


def _name_affinity(source_tokens: set[str] | None, candidate: str) -> float:
    """
    Tie-breaking bonus for a shared name stem.

    This is not how the match is decided -- behaviour is. But when two BO2
    technique sets score identically on behaviour, the one whose name descends
    from the same shader family as the source is the better bet, and ignoring
    that would be throwing away real information.
    """
    if not source_tokens:
        return 0.0
    cand = _name_tokens(candidate)
    if not cand:
        return 0.0
    shared = source_tokens & cand
    if not shared:
        return 0.0
    overlap = len(shared) / len(source_tokens | cand)
    return MAX_NAME_AFFINITY * overlap


class TechsetMatcher:
    """
    Ranks BO2 technique sets against a CODIR material signature.

    Results are cached by signature. A map with 800 materials typically has
    only a few dozen distinct behaviours, so this turns the expensive part of
    material conversion into a handful of scored searches.
    """

    def __init__(self, db: Bo2Database) -> None:
        self.db = db
        #: Keyed by (signature, source techset stem, family, excluded families).
        self._cache: dict[
            tuple[MaterialSignature, frozenset[str], str, frozenset[str]], TechsetMatch
        ] = {}
        # Ignore techsets we know nothing about: a name with no observations
        # cannot be scored, and guessing from the name alone is exactly the
        # string-matching this design rejects.
        self._profiles = [p for p in db.techsets.values() if p.usage > 0]

    def match(
        self,
        signature: MaterialSignature,
        limit: int = 5,
        *,
        source_techset: str = "",
        family: str = "",
        exclude_families: frozenset[str] = frozenset(),
    ) -> TechsetMatch:
        """
        Rank BO2 technique sets for this signature.

        `source_techset` is optional and only used as a tie-breaker.

        `family` and `exclude_families` are hard constraints, not preferences:
        they express which shader families the geometry drawing this material
        is allowed to use. Behaviour can only choose between candidates the
        draw path permits, so the pool is narrowed before scoring rather than
        the winner being second-guessed afterwards.

        Results are cached per (signature, source techset stem, constraint).
        """
        stem = _name_tokens(source_techset)
        key = (signature, frozenset(stem) | {f"={source_techset.lower()}"}, family, exclude_families)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        result = self._exact_family(signature, source_techset, family, exclude_families)
        if result is None:
            result = self._match_uncached(signature, limit, stem, family, exclude_families, source_techset)
        self._cache[key] = result
        return result

    def _exact_family(
        self,
        signature: MaterialSignature,
        source_techset: str,
        family: str,
        exclude_families: frozenset[str],
    ) -> TechsetMatch | None:
        """
        Black Ops II's own copy of the source's shader, when it ships one.

        Black Ops and Black Ops II share much of their shader lineage, and a technique set whose
        name matches the source's exactly -- `mc_unlit_replace` and Black Ops II's
        `mc_unlit_replace_3j970129` -- is the same shader, not a lookalike. Behaviour scoring
        found it for 19 of zombie_coast's 31 such materials and missed 12, choosing instead a
        screen-display shader, `mc_sw4_3d_vcs`, for eight glowing lights. That shader's
        vignette, line, mask and lookup inputs had nothing to bind, so every one rendered as
        flat cyan: the lighthouse and ship windows.

        Only an exact name match counts, only among candidates the draw path permits, and only
        when Black Ops II has **exactly one** variant of it. Several variants under one name
        differ in behaviour the name does not carry: the first version of this rule took the
        most-used and moved five of zombie_coast's effect materials from their scored
        `effect_842ee834` / `effect_143ew169` / `effect_5f6f0490` to `effect_w77q49e8`, which can
        change an additive effect into a blended one. Those were restored. Anything ambiguous
        falls through to behaviour scoring, unchanged.
        """
        if not source_techset or not self._profiles:
            return None
        wanted = source_techset.strip().lower()
        exact = [
            p for p in self._candidates(family, exclude_families)
            if re.sub(r"_[a-z0-9]{8}$", "", p.name.lower()) == wanted
        ]
        if len(exact) != 1:
            return None
        best = exact[0]
        expected = best.dominant_semantics()
        provided = set(signature.semantics)
        return TechsetMatch(
            techset=best.name,
            score=MAX_SCORE,
            reasons=[f"Black Ops II ships the source's own shader, `{source_techset}`, as `{best.name}`"],
            missing_semantics=sorted(expected - provided, key=str),
            dropped_semantics=sorted(provided - best.all_semantics(), key=str),
            degraded_db=self.db.degraded,
        )

    def _candidates(
        self, family: str, exclude_families: frozenset[str]
    ) -> list[TechsetProfile]:
        if not family and not exclude_families:
            return self._profiles
        return [
            p
            for p in self._profiles
            if (not family or techset_family(p.name) == family)
            and techset_family(p.name) not in exclude_families
        ]

    def _match_uncached(
        self,
        signature: MaterialSignature,
        limit: int,
        source_tokens: set[str],
        family: str = "",
        exclude_families: frozenset[str] = frozenset(),
        source_techset: str = "",
    ) -> TechsetMatch:
        if not self._profiles:
            return TechsetMatch(
                techset="",
                score=0.0,
                reasons=["no BO2 technique sets are known; configure a Black Ops II install"],
                degraded_db=True,
            )

        profiles = [p for p in self._candidates(family, exclude_families)
                    if behaviour_compatible(source_techset, p.name)]
        if not profiles:
            # Returning the best of the wrong family would be worse than
            # returning nothing: it links cleanly and then kills the level.
            return TechsetMatch(
                techset="",
                score=0.0,
                reasons=[
                    f"no `{family}_` technique set is known, and the geometry that "
                    "draws this material cannot use any other family"
                ],
                degraded_db=self.db.degraded,
            )

        scored = [self._score(p, signature, source_tokens) for p in profiles]
        # Nothing here is ever an exact translation: a different engine's shader reproducing the
        # same intent is at best very close -- so the confidence is capped, after ranking.
        ordered = [
            Scored(value=s.value, score=min(clamp(s.score), MAX_SCORE), reasons=s.reasons)
            for s in rank(scored, limit=limit)
        ]
        best = ordered[0]

        profile = self.db.techsets[best.value]
        expected = profile.dominant_semantics()
        provided = set(signature.semantics)

        return TechsetMatch(
            techset=best.value,
            score=best.score,
            reasons=best.reasons,
            alternatives=ordered[1:],
            missing_semantics=sorted(expected - provided, key=str),
            dropped_semantics=sorted(provided - profile.all_semantics(), key=str),
            degraded_db=self.db.degraded,
        )

    # ---- scoring ---------------------------------------------------------

    def _score(
        self,
        profile: TechsetProfile,
        sig: MaterialSignature,
        source_tokens: set[str] | None = None,
    ) -> Scored:
        reasons: list[str] = []

        sem = self._score_semantics(profile, sig, reasons)
        blend = self._score_blend(profile, sig, reasons)
        surface = self._score_surface(profile, sig, reasons)
        flags = self._score_flags(profile, sig, reasons)
        region = 1.0 if sig.camera_region in profile.camera_regions else 0.5

        total = (
            sem * W_SEMANTICS
            + blend * W_BLEND
            + surface * W_SURFACE
            + flags * W_FLAGS
            + region * W_REGION
        )

        # Usage prior: break ties towards technique sets the game leans on.
        # Capped small so it can never outweigh behaviour.
        prior = min(0.04, profile.usage / 10000.0)
        if prior > 0.005:
            reasons.append(f"used by {profile.usage} stock materials")

        affinity = _name_affinity(source_tokens, profile.name)
        if affinity > 0:
            reasons.append(
                f"technique-set name shares "
                + ", ".join(sorted(_name_tokens(profile.name) & (source_tokens or set())))
                + " with the source"
            )

        score = total + prior + affinity

        # A match made without knowing what the source binds is a guess, and a
        # guess must not outrank a match that was actually reasoned about.
        # Without this cap, an unreadable material lands on the most popular
        # techset at full confidence -- which is how these tools end up
        # reporting 95% on a map that renders wrong.
        if not sig.semantics_known:
            score = min(score, NO_EVIDENCE_CEILING)
            reasons.append(
                f"{sig.texture_count} texture slot(s) could not be classified; "
                "match is based on render state alone"
            )

        # Ranked on the raw score; the reported confidence is capped in `_match_uncached`.
        # Capping here flattened every strong candidate to MAX_SCORE and the tie went to the
        # shortest name: zombie_coast's iceberg (colour, normal, specular) got
        # `mc_lit_sm_r0c0_77e21qq8`, which binds colour only, over `mc_lit_sm_r0c0n0s0_zqq1fze7`,
        # which binds all three and 298 stock materials use.
        return Scored(value=profile.name, score=max(score, 0.0), reasons=reasons)

    def _score_semantics(
        self, profile: TechsetProfile, sig: MaterialSignature, reasons: list[str]
    ) -> float:
        expected = profile.dominant_semantics()
        available = profile.all_semantics()
        provided = set(sig.semantics)

        if not expected and not provided:
            reasons.append("neither side binds textures")
            return 0.8

        satisfied = expected & provided
        missing = expected - provided
        dropped = provided - available

        score = 1.0

        # Missing a slot the techset samples is the expensive failure.
        for s in missing:
            penalty = 0.45 if s in _CORE_SEMANTICS else 0.15
            score -= penalty
        if missing:
            reasons.append(
                "source does not supply " + ", ".join(sorted(str(s) for s in missing))
            )

        # A source texture with nowhere to go is a loss of detail, not a bug.
        for _ in dropped:
            score -= 0.06
        if dropped:
            reasons.append(
                "BO2 techset cannot bind " + ", ".join(sorted(str(s) for s in dropped))
            )

        if satisfied:
            reasons.append(
                "matches " + ", ".join(sorted(str(s) for s in satisfied))
            )

        return clamp(score)

    def _score_blend(
        self, profile: TechsetProfile, sig: MaterialSignature, reasons: list[str]
    ) -> float:
        if not profile.blends:
            return 0.5
        total = sum(profile.blends.values())
        share = profile.blends.get(str(sig.blend), 0) / total

        if share >= 0.5:
            reasons.append(f"blend mode {sig.blend} is this techset's normal use")
            return 1.0
        if share > 0.0:
            return 0.55 + share

        # Opaque and alpha-tested are close enough to substitute badly but
        # survivably; a transparent surface landing on an opaque techset is not.
        dominant = profile.dominant_blend()
        near = {
            (BlendMode.OPAQUE, BlendMode.ALPHA_TEST),
            (BlendMode.ALPHA_TEST, BlendMode.OPAQUE),
            (BlendMode.BLEND, BlendMode.ADD),
            (BlendMode.ADD, BlendMode.BLEND),
        }
        if (sig.blend, dominant) in near:
            reasons.append(f"blend {sig.blend} approximated by {dominant}")
            return 0.45
        reasons.append(f"blend mismatch: source {sig.blend}, techset {dominant}")
        return 0.05

    def _score_surface(
        self, profile: TechsetProfile, sig: MaterialSignature, reasons: list[str]
    ) -> float:
        if sig.surface_class is SurfaceClass.UNKNOWN or not profile.surfaces:
            return 0.6
        total = sum(profile.surfaces.values())
        share = profile.surfaces.get(str(sig.surface_class), 0) / total
        if share >= 0.4:
            reasons.append(f"used on {sig.surface_class} surfaces")
            return 1.0
        return clamp(0.35 + share)

    def _score_flags(
        self, profile: TechsetProfile, sig: MaterialSignature, reasons: list[str]
    ) -> float:
        score = 1.0
        if sig.decal and profile.decal_ratio < 0.2:
            score -= 0.5
            reasons.append("source is a decal but this techset rarely is")
        if not sig.decal and profile.decal_ratio > 0.8:
            score -= 0.3
        if sig.two_sided and profile.two_sided_ratio < 0.2:
            score -= 0.25
            reasons.append("source is two-sided but this techset usually is not")
        return clamp(score)

    # ---- introspection ---------------------------------------------------

    def cache_stats(self) -> dict[str, int]:
        return {
            "distinct_signatures": len(self._cache),
            "candidate_techsets": len(self._profiles),
        }

    def explain(
        self, signature: MaterialSignature, limit: int = 5, source_techset: str = ""
    ) -> str:
        """Human-readable ranking, for the Material Converter page."""
        m = self.match(signature, limit=limit, source_techset=source_techset)
        lines = [
            f"Signature: {signature.describe()}",
            f"Chosen:    {m.techset or '(none)'}  {m.score * 100:.0f}%"
            + ("" if m.reliable else "   [UNRELIABLE]"),
        ]
        for r in m.reasons:
            lines.append(f"           - {r}")
        if m.alternatives:
            lines.append("Runners-up:")
            for a in m.alternatives:
                lines.append(f"  {a.score * 100:5.0f}%  {a.value}")
        return "\n".join(lines)
