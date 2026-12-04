"""
Sound conversion by alias substitution.

The source audio genuinely cannot be ported. Verified in both directions:

  * Black Ops' entire install is fastfiles, IWDs and video -- there is no loose
    audio anywhere, and OpenAssetTools extracts zero content from all three of
    the sound asset types it recognises for T5. There is nothing to read.

  * Black Ops II's *shared* zones dump an alias CSV with a header row and no
    data, which is what made this look impossible at first glance.

But Black Ops II's **map** fastfiles dump thousands of real alias rows, and
scripts never reference audio by filename -- they reference it by alias:

    playSound( "zmb_laugh" );

So sound is made to work the same way FX is: the source alias is matched
against Black Ops II's own alias catalogue and the call is rewritten. The map
then plays Black Ops II audio at the moments the original played its own.

Aliases are loaded per map, so an alias that appears in several banks is much
more likely to be resident whatever map the mod runs on. `sound_ubiquity`
captures that, and the matcher prefers widely-defined aliases.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from codport.core.confidence import clamp
from codport.core.errors import Category, FindingLog, Severity
from codport.gsc.translator import SOUND_CALLS, sound_alias_arg

#: Alias-name tokens that carry no discriminating meaning.
_STOPWORDS: frozenset[str] = frozenset(
    {"sfx", "snd", "sound", "zmb", "zm", "mp", "sp", "amb", "evt", "01", "02", "03"}
)

#: Concept -> words implying it. Audio names are terse, so concepts do most of
#: the work when no direct name match exists.
_CONCEPTS: dict[str, tuple[str, ...]] = {
    "explosion": ("explo", "blast", "boom", "detonate", "grenade", "bomb"),
    "gunfire": ("fire", "shot", "shoot", "gun", "weap", "rifle", "pistol"),
    "impact": ("impact", "hit", "ric", "bullet", "thud"),
    "electric": ("elec", "spark", "tesla", "zap", "shock", "arc", "power"),
    "machine": ("machine", "motor", "engine", "generator", "fan", "pump", "gear"),
    "door": ("door", "gate", "hatch", "open", "close", "slide"),
    "debris": ("debris", "rubble", "crash", "break", "smash", "shatter", "glass"),
    "footstep": ("step", "foot", "walk", "run"),
    "voice": ("vox", "voice", "dialog", "speech", "announce", "laugh", "scream", "yell"),
    "zombie": ("zombie", "undead", "ghoul", "moan", "groan"),
    "ambient": ("amb", "ambient", "wind", "rain", "atmos", "room", "loop"),
    "music": ("music", "song", "track", "stinger", "theme"),
    "water": ("water", "splash", "drip", "liquid"),
    "fire": ("fire", "flame", "burn", "ignite"),
    "metal": ("metal", "steel", "clang", "chain"),
    "ui": ("ui", "menu", "select", "beep", "blip", "click", "hud"),
    "teleport": ("teleport", "portal", "warp", "transport"),
    "alarm": ("alarm", "siren", "buzz", "bell", "ring"),
}


def _tokens(alias: str) -> set[str]:
    parts = re.split(r"[^a-z0-9]+", alias.lower())
    return {p for p in parts if p and p not in _STOPWORDS and len(p) > 1}


def _concepts(alias: str) -> set[str]:
    lowered = alias.lower()
    return {c for c, words in _CONCEPTS.items() if any(w in lowered for w in words)}


#: Below this, no substitution is offered.
#:
#: Raised from an initial 0.38 after inspecting real output: at that level an
#: electrical effect was being pointed at a menu click, which is precisely the
#: "wrong sound at a scripted moment" this is supposed to avoid. Fewer, better
#: substitutions beat more, worse ones -- silence is an honest failure mode.
MIN_SUBSTITUTION_SCORE = 0.55


@dataclass
class SoundSubstitution:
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


class SoundMatcher:
    """Matches source alias names against Black Ops II's alias catalogue."""

    def __init__(self, stock: set[str], ubiquity: dict[str, int] | None = None) -> None:
        self.stock = sorted(stock)
        self.ubiquity = ubiquity or {}
        self._lower = {a.lower(): a for a in self.stock}
        self._tokens = {a: _tokens(a) for a in self.stock}
        self._concepts = {a: _concepts(a) for a in self.stock}
        self._max_ubiquity = max(self.ubiquity.values()) if self.ubiquity else 1
        self._cache: dict[str, SoundSubstitution] = {}

    def match(self, source: str) -> SoundSubstitution:
        cached = self._cache.get(source)
        if cached is not None:
            return cached
        result = self._match_uncached(source)
        self._cache[source] = result
        return result

    def _ubiquity_bonus(self, alias: str) -> float:
        """
        Small preference for aliases many banks define.

        Capped low: it breaks ties between similar candidates, it never
        overrides a better semantic match.
        """
        if not self.ubiquity:
            return 0.0
        return 0.06 * (self.ubiquity.get(alias, 1) / self._max_ubiquity)

    def _match_uncached(self, source: str) -> SoundSubstitution:
        if not self.stock:
            return SoundSubstitution(
                source=source, reasons=["no Black Ops II alias catalogue is known"]
            )

        # 1. The alias name survived. Common for shared Treyarch audio.
        exact = self._lower.get(source.lower())
        if exact:
            return SoundSubstitution(
                source=source, target=exact, score=1.0, exact=True,
                reasons=["Black Ops II defines an alias of the same name"],
            )

        source_tokens = _tokens(source)
        source_concepts = _concepts(source)

        best: SoundSubstitution | None = None
        for candidate in self.stock:
            reasons: list[str] = []

            shared_concepts = source_concepts & self._concepts[candidate]
            concept_score = (
                len(shared_concepts) / len(source_concepts | self._concepts[candidate])
                if (source_concepts or self._concepts[candidate])
                else 0.0
            )
            if shared_concepts:
                reasons.append("both are " + "/".join(sorted(shared_concepts)) + " sounds")

            shared_tokens = source_tokens & self._tokens[candidate]
            token_score = (
                len(shared_tokens) / len(source_tokens | self._tokens[candidate])
                if (source_tokens or self._tokens[candidate])
                else 0.0
            )
            if shared_tokens:
                reasons.append("shares " + ", ".join(sorted(shared_tokens)))

            score = clamp(
                concept_score * 0.55 + token_score * 0.45 + self._ubiquity_bonus(candidate)
            )
            if best is None or score > best.score:
                best = SoundSubstitution(
                    source=source, target=candidate, score=score, reasons=reasons
                )

        if best is None or best.score < MIN_SUBSTITUTION_SCORE:
            return SoundSubstitution(
                source=source,
                reasons=[
                    "no Black Ops II alias is close enough; left unresolved rather "
                    "than playing the wrong sound at a scripted moment"
                ],
            )
        return best


@dataclass
class SoundConversionSummary:
    substitutions: dict[str, SoundSubstitution] = field(default_factory=dict)
    rewrites: dict[str, str] = field(default_factory=dict)

    @property
    def resolved_count(self) -> int:
        return sum(1 for s in self.substitutions.values() if s.resolved)

    @property
    def exact_count(self) -> int:
        return sum(1 for s in self.substitutions.values() if s.exact)

    def confidence(self) -> float:
        if not self.substitutions:
            return 0.0
        return sum(s.score for s in self.substitutions.values()) / len(self.substitutions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": len(self.substitutions),
            "resolved": self.resolved_count,
            "exact": self.exact_count,
            "confidence": round(self.confidence(), 4),
            "substitutions": [s.to_dict() for s in self.substitutions.values()],
        }


def collect_sound_aliases(package: Any) -> set[str]:
    """
    Find every sound alias the map's scripts reference.

    Parsed rather than text-searched, so an alias mentioned in a comment or an
    unrelated string is not picked up.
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
            if node.name.lower() not in SOUND_CALLS or not node.args:
                continue
            alias = sound_alias_arg(node)
            if alias is not None:
                found.add(alias.value)
    return found


def script_strings(package: Any) -> set[str]:
    """
    Every string literal in the map's scripts.

    An alias is not only named by a playSound call: Black Ops wraps them
    (`play_sound_at_pos( "door_slide_open", origin )`, `play_loopsound_on_ent`), and a
    table of names can be built long before it is played. Matched against the alias names a
    bank defines, a literal is a precise test -- an unrelated string equal to an alias name
    costs one extra row.
    """
    from codport.gsc import ast
    from codport.gsc.parser import parse

    found: set[str] = set()
    for script in (getattr(package, "scripts", None) or {}).values():
        if not script.source:
            continue
        for node in parse(script.source, script.name).script.walk():
            if isinstance(node, ast.Literal) and node.kind == "string" and node.value:
                found.add(node.value)
    return found


def convert_sounds(
    source_aliases: set[str], context: Any, findings: FindingLog,
    source_defined: set[str] | None = None,
) -> SoundConversionSummary:
    """
    Resolve every alias the map uses to a Black Ops II alias where possible.

    `source_defined` is every alias the source game's banks define (lower case), when they were read.
    An alias outside it was silent in the original too -- zombie_coast's scripts play `door_deny`
    and `door_slide_open`, which no Black Ops bank has -- so it gets an alias of the same name or
    stays silent; a guess would play a helicopter door where the original played nothing.
    """
    summary = SoundConversionSummary()
    database = context.bo2db
    stock = database.stock_sounds if database else set()
    ubiquity = database.sound_ubiquity if database else {}

    silent_in_source: list[str] = []
    if source_defined:
        known = {s.lower() for s in source_defined}
        stock_names = {s.lower() for s in stock}
        silent_in_source = sorted(a for a in source_aliases
                                  if a.lower() not in known and a.lower() not in stock_names)
        source_aliases = set(source_aliases) - set(silent_in_source)
        if silent_in_source:
            findings.emit(
                "SND_SILENT_IN_SOURCE",
                Category.SOUND,
                Severity.INFO,
                f"{len(silent_in_source)} aliases the scripts play are defined by no source bank, "
                "so they were silent in the original and stay silent",
                detail={"aliases": silent_in_source[:40]},
            )

    if not source_aliases:
        return summary

    if not stock:
        findings.emit(
            "SND_NO_CATALOGUE",
            Category.SOUND,
            Severity.WARNING,
            f"{len(source_aliases)} sound aliases are used but Black Ops II's alias "
            "catalogue is unknown, so none can be substituted",
            likely_cause=(
                "Alias names are learned from Black Ops II map fastfiles; the shared "
                "zones contain only a CSV header."
            ),
            suggested_fix="Rebuild the BO2 database with a Black Ops II install set.",
        )
        return summary

    matcher = SoundMatcher(stock, ubiquity)
    for alias in sorted(source_aliases):
        substitution = matcher.match(alias)
        summary.substitutions[alias] = substitution
        if substitution.resolved:
            summary.rewrites[alias] = substitution.target

    unresolved = [s for s in summary.substitutions.values() if not s.resolved]
    approximate = [s for s in summary.substitutions.values() if s.resolved and not s.exact]

    findings.emit(
        "SND_SUBSTITUTED",
        Category.SOUND,
        Severity.NOTE,
        f"{summary.resolved_count} of {len(summary.substitutions)} sound aliases "
        f"resolved to Black Ops II equivalents ({summary.exact_count} exact)",
        likely_cause=(
            "These aliases have no target-compatible recovered audio prepared, so "
            "aliases are substituted from Black Ops II's own catalogue rather than "
            "the original waveforms being ported."
        ),
        suggested_fix="Review the substitutions in reports/findings.json.",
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
            "SND_UNRESOLVED",
            Category.SOUND,
            Severity.WARNING,
            f"{len(unresolved)} sound aliases have no Black Ops II equivalent and "
            "will be silent",
            likely_cause="Nothing in the catalogue is close enough to substitute.",
            suggested_fix=(
                "Supply your own audio through a Black Ops II sound pipeline, or map "
                "the alias by hand in project.json."
            ),
            detail={"aliases": [s.source for s in unresolved][:40]},
        )

    findings.emit(
        "SND_NOT_ORIGINAL_AUDIO",
        Category.SOUND,
        Severity.NOTE,
        "ported audio is Black Ops II's, not the source game's",
        likely_cause=(
            "Original waveforms were not prepared for these aliases. Substitution makes the "
            "map audible at the right moments; it does not reproduce the original."
        ),
        suggested_fix="See docs/LIMITATIONS.md for what would be needed to do better.",
        confidence=summary.confidence(),
    )

    return summary
