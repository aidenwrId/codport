"""
Confidence arithmetic.

Every conversion this tool performs is an approximation of something the BO2
engine may not be able to express exactly. Rather than pretend otherwise, each
converter reports how sure it is, and those numbers compose upwards into the
port fidelity score.

The rules here exist so that scores stay honest:

  * combining evidence never invents certainty (`combine` is a weighted mean,
    and it is capped by its own weakest *required* input),
  * a chain of conversions multiplies, because errors stack,
  * anything we did not actually verify is reported as unknown, not as 100%.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Iterable, Sequence

# Named anchors so converters do not sprinkle magic floats everywhere.
EXACT = 1.0           # byte-for-byte or provably equivalent
STRONG = 0.92         # different encoding, same meaning, verified
GOOD = 0.80           # well-understood mapping, minor loss
APPROXIMATE = 0.60    # reconstructed from observable behaviour
WEAK = 0.35           # best guess, visibly different
NONE = 0.0            # not converted


class Grade(enum.StrEnum):
    EXACT = "exact"
    STRONG = "strong"
    GOOD = "good"
    APPROXIMATE = "approximate"
    WEAK = "weak"
    FAILED = "failed"

    @classmethod
    def of(cls, score: float) -> "Grade":
        if score >= 0.995:
            return cls.EXACT
        if score >= 0.88:
            return cls.STRONG
        if score >= 0.72:
            return cls.GOOD
        if score >= 0.50:
            return cls.APPROXIMATE
        if score > 0.0:
            return cls.WEAK
        return cls.FAILED


def clamp(value: float) -> float:
    return 0.0 if value < 0.0 else 1.0 if value > 1.0 else float(value)


def chain(*scores: float) -> float:
    """
    Confidence of a multi-stage conversion.

    Source -> CODIR -> BO2 is two lossy steps; the result cannot be more
    trustworthy than the product of the steps.
    """
    out = 1.0
    for s in scores:
        out *= clamp(s)
    return out


def combine(parts: Sequence[tuple[float, float]], *, floor_on_required: bool = True) -> float:
    """
    Weighted mean of (score, weight) pairs.

    `floor_on_required` caps the result at the lowest score whose weight is at
    or above the mean weight. Without it, one catastrophic component can be
    averaged away by a crowd of trivial successes -- which is exactly how
    conversion tools end up claiming 95% on a map that does not load.
    """
    pairs = [(clamp(s), float(w)) for s, w in parts if w > 0]
    if not pairs:
        return 0.0

    total_weight = sum(w for _, w in pairs)
    mean = sum(s * w for s, w in pairs) / total_weight

    if not floor_on_required:
        return clamp(mean)

    avg_weight = total_weight / len(pairs)
    significant = [s for s, w in pairs if w >= avg_weight]
    cap = max(significant) if significant else 1.0
    return clamp(min(mean, cap))


@dataclass(slots=True)
class Scored:
    """A candidate with a score and the reasons behind it."""

    value: str
    score: float
    reasons: list[str] = field(default_factory=list)

    def explain(self) -> str:
        return f"{self.value} ({self.score * 100:.0f}%): " + "; ".join(self.reasons)


def rank(candidates: Iterable[Scored], limit: int = 5) -> list[Scored]:
    """Highest score first; ties broken by shorter name (less exotic)."""
    ordered = sorted(candidates, key=lambda c: (-c.score, len(c.value), c.value))
    return ordered[:limit]


@dataclass(slots=True)
class Dimension:
    """
    One axis of the fidelity report (Geometry, Textures, Lighting, ...).

    `measured` is False when nothing in the source exercised this dimension --
    a map with no FX should not be scored 100% on FX, it should be reported as
    not applicable.
    """

    name: str
    score: float = 0.0
    weight: float = 1.0
    measured: bool = False
    sample_size: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def grade(self) -> Grade:
        return Grade.of(self.score)

    @property
    def percent(self) -> str:
        return "n/a" if not self.measured else f"{self.score * 100:.0f}%"

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "score": round(self.score, 4) if self.measured else None,
            "percent": self.percent,
            "grade": str(self.grade) if self.measured else "not_applicable",
            "weight": self.weight,
            "measured": self.measured,
            "sample_size": self.sample_size,
            "notes": self.notes,
        }
