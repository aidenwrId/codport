"""
Effect conversion: port what can be ported, substitute only the rest.

An effect resolves one of two ways, in this order.

**Ported.** If the source fastfile yielded an FX package for it, the effect is
rebuilt as a real `FxEffectDef` in the Black Ops II zone. This is a true
conversion, not an approximation: `FxElemDef` is byte-identical in T5 and T6
(292 bytes, all 45 fields at matching offsets, matching `FxElemType` ordinals,
asserted at compile time in `FxEffectDefDumperT5.cpp`), so the element array is
copied verbatim and only the asset pointers inside it are re-resolved by name.
Every spawn rate, lifetime, velocity range, colour curve and collision box
survives exactly. A ported effect **keeps its original path**, so the map's
`loadfx` calls need no rewriting at all.

This is what makes effects like `fx_mp_fumes_vent_md_ext`, the heat distortion
and the morgue mist possible: Black Ops II's catalogue contains no vent fumes,
no steam and no mist, so no substitution could ever have covered them.

**Substituted.** An effect with no package -- typically one that lived in a
shared zone the port did not read -- still falls back to matching against Black
Ops II's own catalogue by name and concept, and the `loadfx` call is rewritten.
That remains a substitution, is reported as one, and an effect with no
plausible match is left unresolved rather than pointed at something arbitrary:
a wrong effect looks deliberate and is harder to spot than a missing one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from codport.core.confidence import clamp
from codport.core.errors import Category, FindingLog, Severity

#: Path tokens that carry no meaning for matching.
_STOPWORDS: frozenset[str] = frozenset({"fx", "maps", "env", "system", "elements", "os", "em"})

#: Concept -> words that imply it. Used when no direct name match exists, so a
#: source effect still lands on something behaviourally similar.
_CONCEPTS: dict[str, tuple[str, ...]] = {
    "fire": ("fire", "flame", "burn", "ember", "torch"),
    "smoke": ("smoke", "fog", "steam", "vapor", "vapour"),
    "spark": ("spark", "electric", "elec", "tesla", "arc", "shock", "lightning", "zap"),
    "explosion": ("explode", "explosion", "blast", "detonate", "grenade"),
    "blood": ("blood", "gib", "flesh", "gore", "splat"),
    "dust": ("dust", "dirt", "debris", "sand", "rubble"),
    "water": ("water", "splash", "drip", "ripple", "rain"),
    "snow": ("snow", "ice", "frost", "blizzard"),
    "light": ("light", "glow", "flare", "beam", "ray", "corona"),
    "impact": ("impact", "hit", "bullet", "ricochet"),
    "muzzle": ("muzzle", "flash", "tracer"),
    "steam": ("steam", "vent", "geyser"),
}


def _tokens(path: str) -> set[str]:
    parts = re.split(r"[^a-z0-9]+", path.lower())
    return {p for p in parts if p and p not in _STOPWORDS and len(p) > 1}


def _concepts(path: str) -> set[str]:
    lowered = path.lower()
    return {
        concept
        for concept, words in _CONCEPTS.items()
        if any(word in lowered for word in words)
    }


@dataclass
class FxSubstitution:
    source: str
    target: str = ""
    score: float = 0.0
    exact: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def resolved(self) -> bool:
        return bool(self.target)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "score": round(self.score, 3),
            "exact": self.exact,
            "resolved": self.resolved,
            "reasons": self.reasons,
        }


#: Below this, no substitution is offered. A wrong effect reads as a deliberate
#: choice and is harder to spot than a missing one.
MIN_SUBSTITUTION_SCORE = 0.34


class FxMatcher:
    """Matches source effect paths against Black Ops II's catalogue."""

    def __init__(self, stock_fx: set[str]) -> None:
        self.stock = sorted(stock_fx)
        self._by_name = {p.rsplit("/", 1)[-1].lower(): p for p in self.stock}
        self._tokens = {p: _tokens(p) for p in self.stock}
        self._concepts = {p: _concepts(p) for p in self.stock}
        self._cache: dict[str, FxSubstitution] = {}

    def match(self, source: str) -> FxSubstitution:
        cached = self._cache.get(source)
        if cached is not None:
            return cached
        result = self._match_uncached(source)
        self._cache[source] = result
        return result

    def _match_uncached(self, source: str) -> FxSubstitution:
        if not self.stock:
            return FxSubstitution(source=source, reasons=["no Black Ops II effects known"])

        # 1. The exact path survived between generations. Common for shared
        #    impact and weapon effects.
        for candidate in self.stock:
            if candidate.lower() == source.lower():
                return FxSubstitution(
                    source=source, target=candidate, score=1.0, exact=True,
                    reasons=["identical effect path exists in Black Ops II"],
                )

        # 2. Same leaf name in a different folder.
        leaf = source.rsplit("/", 1)[-1].lower()
        if leaf in self._by_name:
            target = self._by_name[leaf]
            return FxSubstitution(
                source=source, target=target, score=0.9,
                reasons=[f"same effect name under {target.rsplit('/', 1)[0]}"],
            )

        # 3. Behavioural similarity: shared concepts, then shared path tokens.
        source_tokens = _tokens(source)
        source_concepts = _concepts(source)

        best: FxSubstitution | None = None
        for candidate in self.stock:
            reasons: list[str] = []

            shared_concepts = source_concepts & self._concepts[candidate]
            concept_score = (
                len(shared_concepts) / len(source_concepts | self._concepts[candidate])
                if (source_concepts or self._concepts[candidate])
                else 0.0
            )
            if shared_concepts:
                reasons.append("both are " + "/".join(sorted(shared_concepts)) + " effects")

            shared_tokens = source_tokens & self._tokens[candidate]
            token_score = (
                len(shared_tokens) / len(source_tokens | self._tokens[candidate])
                if (source_tokens or self._tokens[candidate])
                else 0.0
            )
            if shared_tokens:
                reasons.append("shares " + ", ".join(sorted(shared_tokens)))

            score = clamp(concept_score * 0.65 + token_score * 0.35)
            if best is None or score > best.score:
                best = FxSubstitution(
                    source=source, target=candidate, score=score, reasons=reasons
                )

        if best is None or best.score < MIN_SUBSTITUTION_SCORE:
            return FxSubstitution(
                source=source,
                reasons=[
                    "no Black Ops II effect is behaviourally close enough; leaving it "
                    "unresolved rather than substituting something wrong"
                ],
            )
        return best


def _resolvable_models(context: Any) -> set[str] | None:
    """
    Every xmodel the finished map can resolve, or None if that is unknown.

    The union of what this port converted and what Black Ops II supplies from a
    zone it loads. None means neither is known, and the caller must not reject
    anything on the strength of no evidence.
    """
    names: set[str] = set()
    converter = (getattr(context, "scratch", None) or {}).get("model_converter")
    names.update(getattr(converter, "converted", {}) or {})
    database = getattr(context, "bo2db", None)
    names.update(getattr(database, "linkable_models", set()) or set())
    return names or None


def _unresolvable_models(package: Any, resolvable: set[str] | None) -> set[str]:
    """The model visuals in this effect that nothing will provide."""
    if resolvable is None:
        return set()
    try:
        used = set(package.models())
    except Exception:
        return set()
    return {name for name in used if name and name not in resolvable}


def collect_fx_paths(package: Any) -> set[str]:
    """
    Find every effect path the map's scripts load.

    `loadfx("path")` is how an effect enters a Call of Duty map, so parsing for
    it finds the real set. Done with the GSC parser rather than a text search
    so a path mentioned in a comment or an unrelated string is not picked up.

    Runs before script translation, because the translator needs the
    substitution map in order to rewrite the calls.
    """
    from codport.gsc import ast
    from codport.gsc.parser import parse

    found: set[str] = set()
    for script in package.scripts.values():
        if not script.source:
            continue
        result = parse(script.source, script.name)
        for node in result.script.walk():
            if not isinstance(node, ast.Call):
                continue
            if node.name.lower() != "loadfx" or not node.args:
                continue
            first = node.args[0]
            if isinstance(first, ast.Literal) and first.kind == "string" and first.value:
                found.add(first.value)
    return found


@dataclass
class FxConversionSummary:
    ported: dict[str, Any] = field(default_factory=dict)
    """Effect path -> FxPackage, rebuilt as a real asset in the target zone."""
    substitutions: dict[str, FxSubstitution] = field(default_factory=dict)
    """Effect path -> the BO2 effect standing in for it. Only for unported ones."""
    referenced: list[str] = field(default_factory=list)
    """BO2 effect names to list in the zone as references."""
    rewrites: dict[str, str] = field(default_factory=dict)
    """Source effect path -> BO2 path, for rewriting loadfx calls.

    A ported effect never appears here: it keeps its own path."""

    @property
    def ported_count(self) -> int:
        return len(self.ported)

    @property
    def total_count(self) -> int:
        return len(self.ported) + len(self.substitutions)

    @property
    def resolved_count(self) -> int:
        """Effects that will play: ported plus successfully substituted."""
        return self.ported_count + sum(
            1 for s in self.substitutions.values() if s.resolved
        )

    @property
    def exact_count(self) -> int:
        return sum(1 for s in self.substitutions.values() if s.exact)

    def confidence(self) -> float:
        """
        A ported effect scores 1.0 because it is the source effect, rebuilt
        field for field, rather than something chosen to look like it.
        """
        if not self.total_count:
            return 0.0
        total = float(self.ported_count)
        total += sum(s.score for s in self.substitutions.values())
        return total / self.total_count

    def zone_entries(self) -> list[str]:
        """Effect names to BUILD into the zone, in dependency-friendly order."""
        return sorted(self.ported)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total_count,
            "ported": self.ported_count,
            "resolved": self.resolved_count,
            "exact": self.exact_count,
            "confidence": round(self.confidence(), 4),
            "ported_effects": sorted(self.ported),
            "substitutions": [s.to_dict() for s in self.substitutions.values()],
        }


def _report_ported(summary: FxConversionSummary, findings: FindingLog) -> None:
    """Report the real ports, and flag any element that would draw nothing."""
    elements = sum(p.elem_count for p in summary.ported.values())
    looping = sum(1 for p in summary.ported.values() if p.is_looping)

    findings.emit(
        "FX_PORTED",
        Category.FX,
        Severity.INFO,
        f"{len(summary.ported)} effects ({elements} emitters) were rebuilt from the "
        f"source rather than substituted",
        likely_cause=(
            "FxElemDef is byte-identical between the two games, so each emitter's "
            "timing, velocity, colour and size curves cross over exactly and only "
            "the material, model and sound references need re-linking."
        ),
        confidence=1.0,
        detail={
            "looping": looping,
            "effects": sorted(summary.ported)[:40],
        },
    )

    blank = [
        f"{name} elem {element.index} ({element.type})"
        for name, package in sorted(summary.ported.items())
        for element in package.elements
        if element.draws_without_material
    ]
    if blank:
        findings.emit(
            "FX_ELEMENT_NO_MATERIAL",
            Category.FX,
            Severity.WARNING,
            f"{len(blank)} ported emitters claim visuals but name no material, so "
            "they will spawn and draw nothing",
            likely_cause="The source material was not recovered from the fastfile.",
            suggested_fix="Check that the effect's materials were extracted.",
            detail={"elements": blank[:20]},
        )


#: A re-fit stand-in must be the same effect: the identical path (1.0) or the same name in
#: another folder (0.9).
NAME_MATCH_SCORE = 0.9


def refit_substitutions(summary: FxConversionSummary, reachable: set[str]) -> list[str]:
    """
    Re-point every stand-in the map cannot reach at one it can.

    `reachable` is every effect that will really be loaded with the map. A stand-in outside it
    is matched again against `reachable` alone, and only the same effect by path or by name is
    accepted. Anything else is left unresolved, so its loadfx keeps the source path instead of
    naming an effect nothing loads. Returns one line per change.
    """
    changes: list[str] = []
    if not reachable:
        return changes
    matcher = FxMatcher(reachable)
    for source, substitution in list(summary.substitutions.items()):
        if not substitution.resolved or substitution.target in reachable:
            continue
        replacement = matcher.match(source)
        # Against the few hundred effects a zombies map loads, a behavioural match gave Call of the
        # Dead's zapper light `maps/zombie/fx_zmb_nuke_nuclear_lightning_os` (zombie_coast v28). A
        # wrong effect looks deliberate; a missing one does not.
        if replacement.resolved and replacement.score < NAME_MATCH_SCORE:
            replacement = FxSubstitution(source=source, reasons=["only a behavioural match is loaded"])
        if replacement.resolved:
            summary.substitutions[source] = replacement
            summary.rewrites[source] = replacement.target
        else:
            summary.substitutions[source] = FxSubstitution(
                source=source,
                reasons=[f"{substitution.target} is not loaded with this map and nothing loaded matches"],
            )
            summary.rewrites.pop(source, None)
        changes.append(f"{source}: {substitution.target} -> {replacement.target or 'none'}")
    if changes:
        summary.referenced = list(
            dict.fromkeys(s.target for s in summary.substitutions.values() if s.resolved)
        )
    return changes


def convert_effects(
    source_effects: set[str],
    context: Any,
    findings: FindingLog,
    packages: dict[str, Any] | None = None,
    absent_in_source: set[str] | None = None,
) -> FxConversionSummary:
    """
    Resolve every effect the map uses, preferring a real port to a stand-in.

    `source_effects` are the paths the map's scripts pass to `loadfx`, which is
    where effects actually enter a map. `packages` are the FX packages the
    extractor recovered from the source fastfile, keyed by effect path.
    `absent_in_source` are effects no zone the source map loads has: only an
    exact Black Ops II namesake stands in for one.
    """
    summary = FxConversionSummary()
    database = context.bo2db
    stock = database.stock_fx if database else set()

    if not source_effects:
        return summary

    # Anything the source gave us a package for is rebuilt, not approximated.
    # A ported effect keeps its own path, so no loadfx rewrite is recorded.
    packages = packages or {}
    resolvable = _resolvable_models(context)
    unported: set[str] = set()
    for path in source_effects:
        package = packages.get(path)
        if package is None or package.elem_count <= 0:
            unported.add(path)
            continue

        dangling = _unresolvable_models(package, resolvable)
        if dangling:
            # Porting it would ship an element drawing a model nothing
            # provides. Black Ops II resolves that name to a null XModel
            # without checking the result, and the renderer reads
            # XModel::radius off it during culling -- an access violation the
            # first time the effect comes into view, long after the map has
            # loaded. A substituted effect is a small visual loss; this is the
            # whole level.
            findings.emit(
                "FX_MODEL_UNRESOLVABLE",
                Category.FX,
                Severity.WARNING,
                f"{path} is not ported: it draws model(s) "
                f"{', '.join(sorted(dangling))}, which neither this port nor "
                "Black Ops II provides",
                source_asset=path,
                likely_cause=(
                    "The source model did not convert, and Black Ops II has no "
                    "model of that name in a zone it loads."
                ),
                suggested_fix=(
                    "Shipping it would be a null XModel dereferenced during "
                    "culling, so the effect is substituted instead."
                ),
                auto_repairable=False,
                detail={"models": sorted(dangling)},
            )
            unported.add(path)
            continue

        summary.ported[path] = package

    if summary.ported:
        _report_ported(summary, findings)

    if not unported:
        return summary

    if not stock:
        findings.emit(
            "FX_NO_CATALOGUE",
            Category.FX,
            Severity.WARNING,
            f"{len(unported)} effects have no package to port and Black Ops II's "
            "effect catalogue is unknown, so none of them can be substituted either",
            likely_cause="The BO2 database was built without a game install.",
            suggested_fix="Set the Black Ops II path in Settings and rebuild the "
                          "database.",
        )
        return summary

    matcher = FxMatcher(stock)
    absent = {a.lower() for a in (absent_in_source or ())}
    for path in sorted(unported):
        substitution = matcher.match(path)
        if path.lower() in absent and not substitution.exact:
            # No zone the source map loads has it, so it never played there: zombie_coast's
            # `env/weather/fx_lightning_flash_single` (Zombietron's zone only) had become a
            # first-person rifle muzzle flash (codport.convert.shared_fx).
            substitution = FxSubstitution(source=path, reasons=[
                "no zone the source map loads has this effect; it never played in the original"])
        summary.substitutions[path] = substitution
        if substitution.resolved:
            summary.rewrites[path] = substitution.target
            if substitution.target not in summary.referenced:
                summary.referenced.append(substitution.target)

    unresolved = [s for s in summary.substitutions.values() if not s.resolved]
    approximate = [
        s for s in summary.substitutions.values() if s.resolved and not s.exact
    ]

    substituted = sum(1 for s in summary.substitutions.values() if s.resolved)
    findings.emit(
        "FX_SUBSTITUTED",
        Category.FX,
        Severity.NOTE,
        f"{substituted} of {len(summary.substitutions)} effects with no package "
        f"were substituted from Black Ops II ({summary.exact_count} exact)",
        likely_cause=(
            "These effects were not in the source fastfile -- they live in a shared "
            "zone the port did not read -- so there is nothing to rebuild and a "
            "stand-in is the only option."
        ),
        suggested_fix="Review the substitutions on the Conversion page.",
        confidence=summary.confidence(),
        detail={
            "exact": [s.source for s in summary.substitutions.values() if s.exact][:40],
            "approximate": [
                f"{s.source} -> {s.target} ({s.score * 100:.0f}%)" for s in approximate
            ][:40],
        },
    )

    if unresolved:
        findings.emit(
            "FX_UNRESOLVED",
            Category.FX,
            Severity.WARNING,
            f"{len(unresolved)} effects have no Black Ops II equivalent and will not play",
            likely_cause="Nothing in Black Ops II's catalogue is behaviourally close.",
            suggested_fix=(
                "The loadfx calls are left pointing at the original paths and will "
                "fail to load. Substitute an effect by hand, or remove the call."
            ),
            detail={"effects": [s.source for s in unresolved][:40]},
        )

    return summary
