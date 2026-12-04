"""
Source-versus-port differential.

    SOURCE MAP   vs   CONVERTED BO2 MAP

Compares what the source zone contained against what the converted zone
contains, per asset type and per subsystem. The denominator is always the
source's own inventory -- read from its `.zone` listing -- so coverage is
measured against what was really there rather than against what we happened to
succeed at.
"""

from __future__ import annotations

from typing import Any

from codport.core.interfaces import ConversionContext


def build_diff(context: ConversionContext) -> dict[str, Any]:
    package = context.package
    if package is None:
        return {"available": False, "reason": "nothing has been analysed yet"}

    zone = context.scratch.get("zone_file")
    produced = _produced_counts(zone)

    return {
        "available": True,
        "source_map": package.source.map_name,
        "source_game": package.source.game_label,
        "asset_counts": _asset_counts(package, produced),
        "entities": _entity_diff(context, package),
        "scripts": _script_diff(context, package),
        "materials": _material_diff(context, package),
        "dependencies": _dependency_diff(context),
        "lost": _lost(package, produced),
    }


def _produced_counts(zone: Any) -> dict[str, int]:
    if zone is None:
        return {}
    out: dict[str, int] = {}
    for entry in zone.entries:
        if entry.reference:
            # References are not shipped by us; counting them as produced would
            # overstate coverage.
            continue
        key = str(entry.asset_type)
        out[key] = out.get(key, 0) + 1
    return out


def _asset_counts(package: Any, produced: dict[str, int]) -> list[dict[str, Any]]:
    """Per asset type: what the source had, what we emitted, and the delta."""
    rows: list[dict[str, Any]] = []
    kinds = set(package.inventory) | set(produced)

    for kind in sorted(kinds):
        source_count = package.inventory.get(kind, 0)
        dest_count = produced.get(kind, 0)
        coverage = dest_count / source_count if source_count else None
        rows.append(
            {
                "asset_type": kind,
                "source": source_count,
                "converted": dest_count,
                "delta": dest_count - source_count,
                "coverage": round(coverage, 3) if coverage is not None else None,
                "coverage_percent": f"{coverage * 100:.0f}%" if coverage is not None else "n/a",
            }
        )
    return rows


def _entity_diff(context: ConversionContext, package: Any) -> dict[str, Any]:
    converted = context.scratch.get("entities")
    source_roles = package.entities.role_counts()

    if converted is None:
        return {"source_total": len(package.entities), "converted_total": 0,
                "source_roles": source_roles, "converted": False}

    dest_roles: dict[str, int] = {}
    for entity in converted.entities:
        dest_roles[str(entity.role)] = dest_roles.get(str(entity.role), 0) + 1

    return {
        "converted": True,
        "source_total": len(package.entities),
        "converted_total": len(converted.entities),
        "source_roles": source_roles,
        "converted_roles": dest_roles,
        "renamed_classes": converted.renamed,
        "unmapped_classes": converted.unmapped,
        "behaviour_adapters": len(converted.adapters),
        "role_deltas": {
            role: dest_roles.get(role, 0) - count
            for role, count in source_roles.items()
            if dest_roles.get(role, 0) != count
        },
    }


def _script_diff(context: ConversionContext, package: Any) -> dict[str, Any]:
    summary = context.scratch.get("scripts")
    if summary is None:
        return {"converted": False, "source_total": len(package.scripts)}

    source_functions = sum(len(s.functions) for s in package.scripts.values())
    converted_functions = sum(
        len(c.translation.functions) for c in summary.converted.values() if c.translation
    )

    return {
        "converted": True,
        "source_total": len(package.scripts),
        "converted_total": len(summary.converted),
        "skipped": summary.skipped,
        "source_functions": source_functions,
        "converted_functions": converted_functions,
        "unsupported_calls": summary.unsupported_calls,
        "missing_assets": summary.missing_assets,
    }


def _material_diff(context: ConversionContext, package: Any) -> dict[str, Any]:
    converter = context.scratch.get("material_converter")
    if converter is None:
        return {"converted": False, "source_total": len(package.materials)}

    buckets = {"exact": 0, "strong": 0, "good": 0, "approximate": 0, "weak": 0}
    for converted in converter.converted.values():
        score = converted.confidence
        if score >= 0.95:
            buckets["exact"] += 1
        elif score >= 0.85:
            buckets["strong"] += 1
        elif score >= 0.7:
            buckets["good"] += 1
        elif score >= 0.5:
            buckets["approximate"] += 1
        else:
            buckets["weak"] += 1

    return {
        "converted": True,
        "source_total": len(package.materials),
        "converted_total": len(converter.converted),
        "distinct_techsets_used": len(converter.techsets_used),
        "match_quality": buckets,
        "techset_map": dict(sorted(package.techsets.items())[:200]),
    }


def _dependency_diff(context: ConversionContext) -> dict[str, Any]:
    graph = context.graph
    if graph is None:
        return {"available": False}

    missing_by_kind: dict[str, int] = {}
    for node in graph.missing():
        missing_by_kind[node.kind] = missing_by_kind.get(node.kind, 0) + 1

    return {
        "available": True,
        "nodes": len(graph),
        "kinds": {str(k): v for k, v in graph.kinds().items()},
        "missing_by_kind": missing_by_kind,
        "orphans": len(graph.orphans()),
        "cycles": len(graph.cycles()),
        "closure_size": len(graph.closure()),
    }


def _lost(package: Any, produced: dict[str, int]) -> list[dict[str, Any]]:
    """
    Asset types present in the source and entirely absent from the port.

    The most important section of the report, so it is computed separately
    rather than left for the reader to spot in a table of numbers.
    """
    rows: list[dict[str, Any]] = []
    for kind, count in sorted(package.inventory.items()):
        if produced.get(kind, 0) == 0 and count > 0:
            rows.append(
                {
                    "asset_type": kind,
                    "source_count": count,
                    "reason": _loss_reason(kind, package),
                }
            )
    return rows


def _loss_reason(kind: str, package: Any) -> str:
    from codport.bo2.schema import NOT_BUILDABLE, AssetType

    try:
        asset_type = AssetType(kind)
    except ValueError:
        return "codport does not convert this asset type."

    reason = NOT_BUILDABLE.get(asset_type)
    if reason:
        return reason

    notes = package.unconverted.get(kind)
    if notes:
        return "; ".join(notes)
    return "Not converted; see the error log for the specific failures."


def render_diff(report: dict[str, Any]) -> str:
    """Plain-text rendering, for the CLI."""
    if not report.get("available"):
        return f"No differential available: {report.get('reason', 'unknown')}"

    lines = [
        f"Source vs Port: {report['source_map']} ({report['source_game']})",
        "=" * 62,
        f"  {'asset type':<18}{'source':>8}{'converted':>11}{'coverage':>11}",
        "-" * 62,
    ]
    for row in report["asset_counts"]:
        lines.append(
            f"  {row['asset_type']:<18}{row['source']:>8}{row['converted']:>11}"
            f"{row['coverage_percent']:>11}"
        )

    lost = report.get("lost") or []
    if lost:
        lines += ["", "Present in the source, absent from the port:"]
        for row in lost:
            lines.append(f"  {row['asset_type']} ({row['source_count']})")
            lines.append(f"    {row['reason']}")

    entities = report.get("entities") or {}
    if entities.get("converted"):
        lines += [
            "",
            f"Entities: {entities['source_total']} -> {entities['converted_total']}",
        ]
        if entities.get("renamed_classes"):
            lines.append(f"  classes translated: {len(entities['renamed_classes'])}")
        if entities.get("unmapped_classes"):
            lines.append(
                f"  without a confirmed BO2 class: "
                f"{sum(entities['unmapped_classes'].values())}"
            )

    scripts = report.get("scripts") or {}
    if scripts.get("converted"):
        lines += [
            "",
            f"Scripts: {scripts['converted_total']} translated, "
            f"{len(scripts.get('skipped') or {})} skipped as engine libraries",
            f"  functions: {scripts['source_functions']} -> "
            f"{scripts['converted_functions']}",
        ]

    return "\n".join(lines)
