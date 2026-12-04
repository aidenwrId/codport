"""
Port fidelity.

    Geometry: 99%
    Textures: 96%
    Materials: 91%
    Lighting: 88%
    ...
    Overall Port Fidelity: 94%

Numbers like these are easy to fabricate and worth nothing when they are. Every
dimension here is computed from something measurable that the pipeline actually
did, and a dimension nothing exercised is reported as **not applicable** rather
than silently scored 100%.

Two rules keep the overall number honest:

  * `combine` caps the weighted mean at the worst *heavily weighted* component,
    so one catastrophic failure cannot be averaged away by a crowd of trivial
    successes.

  * If blocking findings remain, the report says the port is incomplete and
    refuses to describe it as finished, whatever the percentage.

The World dimension is capped low by construction, because Black Ops II has no
public world compiler and no amount of successful asset conversion changes
that.
"""

from __future__ import annotations

from typing import Any

from codport.core.confidence import Dimension, Grade, combine
from codport.core.errors import Severity
from codport.core.interfaces import ConversionContext



def _denominator(context: ConversionContext, key: str, fallback: int) -> int:
    """
    How many assets of this kind the map actually needed.

    Coverage must be measured against the map's requirements, not against
    everything extraction produced. Recovering referenced assets from the
    source game's shared fastfiles pulls in whole zones, so the extracted set
    can be several times the map's own -- scoring against that would report a
    complete conversion as a 6% one.
    """
    needed = context.scratch.get(key)
    return len(needed) if needed else fallback


def build_fidelity(context: ConversionContext, pipeline_result: Any) -> dict[str, Any]:
    """Assemble the fidelity report from what the pipeline measured."""
    package = context.package
    scores: dict[str, float] = context.scratch.get("stage_scores", {})
    dimensions: list[Dimension] = []

    dimensions.append(_geometry(context, package, scores))
    dimensions.append(_textures(context, package, scores))
    dimensions.append(_materials(context, package, scores))
    dimensions.append(_lighting(context))
    dimensions.append(_collision(context))
    dimensions.append(_fx(context, package))
    dimensions.append(_sound(context, package))
    dimensions.append(_entities(context, scores))
    dimensions.append(_scripts(context, scores))
    dimensions.append(_world(context))

    measured = [d for d in dimensions if d.measured]
    overall = combine([(d.score, d.weight) for d in measured]) if measured else 0.0

    blocking = pipeline_result.findings.blocking() if pipeline_result else []
    built = bool(pipeline_result and pipeline_result.link and pipeline_result.link.ok)

    return {
        "overall": round(overall, 4),
        "overall_percent": f"{overall * 100:.0f}%",
        "grade": str(Grade.of(overall)),
        # Legacy field means completion of the build pipeline, not of a port.
        "complete": built and not blocking,
        "build_complete": built and not blocking,
        "port_complete": False,
        "verification": _verification(context, built),
        "verdict": _verdict(overall, built, len(blocking)),
        "built": built,
        "blocking_findings": len(blocking),
        "dimensions": [d.to_dict() for d in dimensions],
        "not_applicable": [d.name for d in dimensions if not d.measured],
        "caveats": _caveats(context, dimensions),
    }


def _verification(context: ConversionContext, built: bool) -> dict[str, Any]:
    """Report observed stages only; glTF generation is not world validation.

    No current stage runs Plutonium or compares recovered world surfaces, so
    these facts must remain unknown even when the linker exits successfully.
    """
    native = context.scratch.get("native_world")
    prepared = bool(native and native.ok)
    return {
        "highest_observed_stage": "linked" if built else (
            "world_input_prepared" if prepared else "analysis_or_conversion"
        ),
        "world_input_prepared": prepared,
        "world_input_kind": ("imported_world_mesh" if native.stats.get('source_surfaces')
                             else "path_node_floor_approximation") if prepared else "unknown",
        "source_world_surfaces_recovered": None,
        "source_collision_recovered": None,
        "world_assets_structurally_validated": None,
        "loads_in_plutonium": None,
        "playable": None,
        "visual_fidelity_verified": None,
        "generated_world_stats": dict(native.stats) if prepared else {},
        "original_audio": context.scratch.get('original_audio', {}),
    }


def _verdict(overall: float, built: bool, blocking: int) -> str:
    """
    One sentence a user can act on.

    Deliberately refuses to say "complete" while anything is blocking, however
    good the percentage looks.
    """
    if not built:
        return (
            "The Black Ops II fastfile was not built, so this is an analysis only, "
            "not a port."
        )
    if blocking:
        return (
            f"The fastfile built, but {blocking} blocking problem(s) remain. "
            "The map is not finished and may not load correctly."
        )
    if overall >= 0.9:
        return (
            "The fastfile built cleanly and most of the map's content came across. "
            "Verify in-game before treating it as done."
        )
    if overall >= 0.7:
        return (
            "The fastfile built cleanly, but significant parts of the map were "
            "approximated or lost. Read the dimension breakdown."
        )
    return (
        "The fastfile built, but the port is a partial one. Most of the map's "
        "content did not come across."
    )


# ---------------------------------------------------------------------------
# dimensions
# ---------------------------------------------------------------------------


def _geometry(context: ConversionContext, package: Any, scores: dict[str, float]) -> Dimension:
    converter = context.scratch.get("model_converter")
    if package is None or not package.models or converter is None:
        return Dimension("Geometry", weight=3.0, measured=False)

    converted = converter.converted
    notes: list[str] = []
    promoted = [c for c in converted.values() if c.promoted_lod >= 0]
    if promoted:
        notes.append(
            f"{len(promoted)} models exceeded the 65535 vertex limit and were "
            "emitted at a lower level of detail"
        )

    # Coverage matters as much as per-model quality: a model that failed to
    # convert at all is a bigger loss than one that lost some detail.
    attempted = len(converted)
    quality = scores.get("models", 0.0)
    required = _denominator(context, "needed_models", len(package.models))
    coverage = attempted / required if required else 0.0
    if coverage < 1.0:
        notes.append(
            f"{required - attempted} of the {required} models this map needs "
            "were not converted"
        )

    return Dimension(
        name="Geometry",
        score=quality * coverage,
        weight=3.0,
        measured=True,
        sample_size=attempted,
        notes=notes,
    )


def _textures(context: ConversionContext, package: Any, scores: dict[str, float]) -> Dimension:
    converter = context.scratch.get("image_converter")
    if package is None or not package.images:
        return Dimension("Textures", weight=2.0, measured=False)
    if converter is None:
        return Dimension("Textures", weight=2.0, measured=False)

    converted = len(converter.converted)
    required = _denominator(context, "needed_images", len(package.images))
    coverage = converted / required if required else 0.0
    notes: list[str] = []
    if coverage < 1.0:
        notes.append(
            f"{required - converted} of the {required} textures this map needs "
            "could not be converted"
        )
    reencoded = sum(1 for c in converter.converted.values() if c.reencoded)
    if reencoded:
        notes.append(f"{reencoded} textures were re-encoded, losing a little quality")

    return Dimension(
        name="Textures",
        score=scores.get("images", 0.0) * coverage,
        weight=2.0,
        measured=True,
        sample_size=converted,
        notes=notes,
    )


def _materials(context: ConversionContext, package: Any, scores: dict[str, float]) -> Dimension:
    converter = context.scratch.get("material_converter")
    if package is None or not package.materials or converter is None:
        return Dimension("Materials", weight=3.0, measured=False)

    converted = converter.converted
    notes: list[str] = []
    poor = [c for c in converted.values() if c.confidence < 0.55]
    if poor:
        notes.append(
            f"{len(poor)} materials landed on a Black Ops II technique set that is "
            "only a rough behavioural match"
        )
    database = context.bo2db
    if database is not None and database.degraded:
        notes.append(
            "the technique-set database is seed data, so matching was far weaker "
            "than it would be with a Black Ops II install configured"
        )

    required = _denominator(context, "needed_materials", len(package.materials))
    coverage = len(converted) / required if required else 0.0
    return Dimension(
        name="Materials",
        score=scores.get("materials", 0.0) * coverage,
        weight=3.0,
        measured=True,
        sample_size=len(converted),
        notes=notes,
    )


def _lighting(context: ConversionContext) -> Dimension:
    world = context.scratch.get("world")
    if world is None:
        return Dimension("Lighting", weight=2.0, measured=False)
    return Dimension(
        name="Lighting",
        score=world.lighting_score,
        weight=2.0,
        measured=True,
        notes=world.lighting_notes,
    )


def _collision(context: ConversionContext) -> Dimension:
    """
    Collision is assembled from stock clip primitives, not compiled.

    Scored on how much of the map got a solid volume, capped well below full
    marks because a reconstructed shell approximates the original's collision
    rather than reproducing it.
    """
    summary = context.scratch.get("collision")
    world = context.scratch.get("world")
    native = context.scratch.get("native_world")

    # A native world build compiles its own clipMap, so the stock-primitive
    # assembler is deliberately skipped. Reporting that as "no collision was
    # generated" was simply wrong -- the map has real compiled collision, from
    # reconstructed geometry rather than the original's.
    if native is not None and getattr(native, "ok", False):
        stats = getattr(native, "stats", {}) or {}
        plates = int(stats.get("floor_plates") or 0)
        ported = int(stats.get("collision_triangles") or 0)

        if ported:
            brushes = int(stats.get("world_brushes") or 0)
            notes = [
                f"compiled from the source map's own collision triangle soup: "
                f"{ported} triangles",
            ]

            if brushes:
                # Both halves of the source's collision are carried: triangles for
                # terrain and patches, convex brushes for the walls. The brushes
                # bring their own planes and their own per-side surface flags --
                # measured on mp_area51, 12 distinct surface types across 12,491
                # sides, 6,364 of them metal -- so a wall sounds and penetrates
                # like the material it is made of.
                notes.append(
                    f"the source's {brushes} convex collision brushes are emitted with "
                    "their own planes, content flags and per-side surface types, so "
                    "brush-built walls are solid and sound like their material"
                )
                score = 0.90
            else:
                # Absent where the source used convex brushes, which in a COD map is
                # most of the walls. Scored below halfway for that reason: a wall you
                # can see and walk through is not most of the way to correct collision.
                notes.append(
                    "the source's convex brushes are NOT emitted, so walls carried by "
                    "brushes are visible without being solid"
                )
                score = 0.45

            if plates:
                notes.append(
                    f"{plates} reconstructed floor plates were added to the collision "
                    "mesh so the map stays walkable where brushes are missing"
                )
            brush_entities = int(stats.get("brush_entities") or 0)
            if brush_entities:
                notes.append(
                    f"{brush_entities} triggers, volumes and script brushmodels are solid, "
                    "built as boxes from the source's own brush model bounds"
                )
            notes.append(
                "the collision triangle soup -- terrain and patches -- carries one "
                "generic surface type, so footsteps and penetration are generic there; "
                "the brushes that make up the walls carry their own"
            )
            return Dimension(
                name="Collision",
                score=score,
                weight=3.0,
                measured=True,
                notes=notes,
            )

        if plates:
            return Dimension(
                name="Collision",
                score=0.60,
                weight=3.0,
                measured=True,
                notes=[
                    f"compiled into a real clipMap from {plates} reconstructed "
                    f"floor plates across {stats.get('storeys', 0)} storeys",
                    f"{int(stats.get('xmodels') or 0)} placed models are solid "
                    "only where the model carries its own collision data, and "
                    "many stock props do not",
                    "the original walls are not recovered, so the shell is open "
                    "where architecture used to enclose it",
                ],
            )

    if summary is None or not summary.entities:
        if world is None:
            return Dimension("Collision", weight=3.0, measured=False)
        return Dimension(
            name="Collision",
            score=0.15,
            weight=3.0,
            measured=True,
            notes=[
                "no collision was generated; models carry only their own "
                "collision LOD and spawned script_models are not solid to players"
            ],
        )

    notes = [
        "Black Ops II has no public BSP compiler, so collision is assembled from "
        "the game's stock invisible clip primitives rather than compiled into a "
        "ClipMap",
        f"{summary.prop_volumes} volumes fitted to placed props by mesh bounds",
    ]
    if summary.floor_plates:
        notes.append(
            f"{summary.floor_plates} floor plates reconstructed from the AI "
            f"path-node cloud across {len(summary.storeys)} storeys"
        )
    else:
        notes.append("no floors reconstructed: the map had too few path nodes")
    if summary.skipped_props:
        notes.append(f"{summary.skipped_props} props got no collision volume")
    notes.append("this is an approximation and must be walked through in game")

    # Coverage: floors matter more than props for a map being traversable.
    score = 0.25
    if summary.prop_volumes:
        score += 0.15
    if summary.floor_plates:
        score += 0.25

    return Dimension(
        name="Collision",
        score=min(score, 0.65),
        weight=3.0,
        measured=True,
        sample_size=summary.total,
        notes=notes,
    )


def _fx(context: ConversionContext, package: Any) -> Dimension:
    """
    Effects score by how they were resolved, port before substitution.

    A ported effect counts fully: it is the source effect rebuilt, with every
    emitter's timing and curves copied verbatim, so there is nothing about it
    that is an approximation. A substituted one counts by its match confidence,
    because it is a different effect chosen to look similar. A map with no
    effects is not applicable rather than zero.
    """
    summary = context.scratch.get("fx")
    if summary is None or not summary.total_count:
        if package is not None and package.inventory.get("fx", 0):
            return Dimension(
                name="FX",
                score=0.0,
                weight=1.0,
                measured=True,
                sample_size=package.inventory.get("fx", 0),
                notes=["effects were not processed in this profile"],
            )
        return Dimension("FX", weight=1.0, measured=False)

    total = summary.total_count
    notes: list[str] = []
    if summary.ported_count:
        notes.append(
            f"{summary.ported_count} effects were rebuilt from the source: FxElemDef "
            "is byte-identical between the two games, so every emitter's timing, "
            "velocity and colour curves cross over exactly"
        )
    substituted = len(summary.substitutions)
    if substituted:
        notes.append(
            f"{substituted} were not in the source fastfile and were substituted "
            f"from Black Ops II's catalogue ({summary.exact_count} an exact path match)"
        )
    unresolved = total - summary.resolved_count
    if unresolved:
        notes.append(f"{unresolved} had no plausible equivalent and will not play")

    return Dimension(
        name="FX",
        score=summary.confidence(),
        weight=1.0,
        measured=True,
        sample_size=total,
        notes=notes,
    )


def _sound(context: ConversionContext, package: Any) -> Dimension:
    """
    Sound is substituted, never ported, and scored as such.

    The source waveforms are not extractable by any public tool, so the score
    reflects how much of the map's audio was successfully pointed at a Black
    Ops II equivalent -- not how faithfully the original was reproduced, which
    is zero either way.
    """
    summary = context.scratch.get("sound")
    if summary is None or not summary.substitutions:
        return Dimension("Sound", weight=1.0, measured=False)

    total = len(summary.substitutions)
    notes = [
        "the source game's audio cannot be extracted, so aliases are substituted "
        "from Black Ops II's own catalogue -- this is BO2 audio, not the original",
        f"{summary.exact_count} matched a Black Ops II alias of the same name",
    ]
    unresolved = total - summary.resolved_count
    if unresolved:
        notes.append(f"{unresolved} aliases had no equivalent and will be silent")

    return Dimension(
        name="Sound",
        score=summary.confidence(),
        weight=1.0,
        measured=True,
        sample_size=total,
        notes=notes,
    )


def _entities(context: ConversionContext, scores: dict[str, float]) -> Dimension:
    converted = context.scratch.get("entities")
    if converted is None:
        return Dimension("Entities", weight=3.0, measured=False)

    notes: list[str] = []
    if converted.unmapped:
        total = sum(converted.unmapped.values())
        notes.append(f"{total} entities have no confirmed Black Ops II class")
    if converted.adapters:
        notes.append(
            f"{len(converted.adapters)} entities need a script behaviour adapter"
        )
    if converted.renamed:
        notes.append(f"{len(converted.renamed)} entity classes were translated")

    return Dimension(
        name="Entities",
        score=scores.get("entities", converted.confidence),
        weight=3.0,
        measured=True,
        sample_size=len(converted.entities),
        notes=notes,
    )


def _scripts(context: ConversionContext, scores: dict[str, float]) -> Dimension:
    summary = context.scratch.get("scripts")
    if summary is None or not summary.converted:
        return Dimension("Scripts", weight=3.0, measured=False)

    notes: list[str] = []
    if summary.unsupported_calls:
        notes.append(
            f"{len(summary.unsupported_calls)} distinct calls have no Black Ops II "
            "equivalent and were flagged rather than replaced"
        )
    failed = [c for c in summary.converted.values() if c.validation_errors]
    if failed:
        notes.append(f"{len(failed)} translated scripts failed to compile")
    if summary.skipped:
        notes.append(
            f"{len(summary.skipped)} source scripts were skipped as engine libraries "
            "that Black Ops II already provides"
        )

    return Dimension(
        name="Scripts",
        score=scores.get("scripts", summary.confidence),
        weight=3.0,
        measured=True,
        sample_size=len(summary.converted),
        notes=notes,
    )


def _world(context: ConversionContext) -> Dimension:
    world = context.scratch.get("world")
    if world is None:
        return Dimension("World", weight=3.0, measured=False)
    from codport.convert.world import world_dimension

    return world_dimension(world)


def _caveats(context: ConversionContext, dimensions: list[Dimension]) -> list[str]:
    """The things a user must know before trusting the number above."""
    out = [
        "An experimental T6 world compiler is available through OAT PR #539. "
        "The current native-world input uses generated path-node floors and "
        "placed props; compiling it does not recover the original architecture.",
        "complete/build_complete describe the build pipeline only. port_complete "
        "remains false: runtime, gameplay and visual verification are not performed.",
        "These scores measure what the pipeline could verify. They are not a "
        "substitute for loading the map and looking at it.",
    ]

    database = context.bo2db
    if database is not None and database.degraded:
        out.append(
            "The Black Ops II compatibility database is seed data. Material scores "
            "are much less trustworthy than they look."
        )

    unmeasured = [d.name for d in dimensions if not d.measured]
    if unmeasured:
        out.append(
            "Not applicable to this map (excluded from the overall score): "
            + ", ".join(unmeasured)
        )
    return out


def render_fidelity(report: dict[str, Any]) -> str:
    """Plain-text rendering, for the CLI."""
    lines = ["Port Fidelity", "=" * 46]
    for dimension in report["dimensions"]:
        name = dimension["name"]
        if not dimension["measured"]:
            lines.append(f"  {name:<14} n/a (not present in this map)")
            continue
        lines.append(f"  {name:<14} {dimension['percent']:>5}   {dimension['grade']}")

    lines.append("-" * 46)
    lines.append(f"  {'OVERALL':<14} {report['overall_percent']:>5}   {report['grade']}")
    lines.append("")
    lines.append(report["verdict"])
    verification = report.get("verification")
    if verification:
        lines.append(f"Observed stage: {verification['highest_observed_stage']}")
        lines.append("Plutonium loading, playability and visual fidelity: unverified")

    caveats = report.get("caveats") or []
    if caveats:
        lines.append("")
        lines.append("Caveats:")
        lines += [f"  - {c}" for c in caveats]
    return "\n".join(lines)
