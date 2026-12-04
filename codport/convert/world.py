"""
World and lighting conversion.

This module is where the tool is most explicit about its ceiling.

A compiled Call of Duty map is three assets: `GfxWorld` (what you see),
`ClipMap` (what you collide with) and `MapEnts` (what runs). The first two are
BSP-compiler output, Black Ops II never received official mod tools, and no
public T6 world compiler exists. **codport cannot author a BO2 GfxWorld or
ClipMap, and does not pretend to.**

What it does instead is everything that genuinely works:

  * **Lighting ports exactly.** The sun, ambient, fog and exposure live on
    worldspawn as key/value pairs that every Call of Duty engine reads at
    runtime, spelled identically. Writing them into a BO2 worldspawn reproduces
    the source's lighting faithfully -- this is a copy, not an approximation.

  * **Placed lights port exactly**, for the same reason: they are entities.

  * **Visible world geometry becomes static xmodels**, which the linker builds
    happily. This is the practical route every working BO2 map port uses.

  * **Brush volumes are written to a Radiant `.map`** so collision can be
    rebuilt by anyone with a compiler in their own workflow.

The lighting match score is computed from what was actually carried across, not
asserted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.codir.entity import CodirEntityList, EntityRole
from codport.codir.world import (
    CodirWorld,
    CollisionStrategy,
    Lighting,
    WorldStrategy,
)
from codport.core.confidence import Dimension, clamp
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import ConversionContext, IWorldConverter, Result

#: CODIR lighting -> worldspawn keys. Identical spelling in every COD engine,
#: which is why this is a copy rather than a translation.
def lighting_to_worldspawn(lighting: Lighting) -> dict[str, str]:
    keys: dict[str, str] = {
        "sundirection": lighting.sun.direction.to_str(),
        "suncolor": lighting.sun.color.to_str(),
        "sunlight": f"{lighting.sun.intensity:g}",
        "sundiffusecolor": lighting.sun.diffuse_color.to_str(),
        "diffusefraction": f"{lighting.sun.diffuse_fraction:g}",
        "sunradiosity": f"{lighting.sun.radiosity:g}",
        "ambient": f"{lighting.ambient_scale:g}",
        "_color": lighting.ambient.to_str(),
        "exposure": f"{lighting.exposure:g}",
    }
    if lighting.sky_model:
        keys["skyboxmodel"] = lighting.sky_model
    if lighting.fog.enabled:
        keys["fogcolor"] = lighting.fog.color.to_str()
        keys["fognear"] = f"{lighting.fog.start_distance:g}"
        keys["foghalfdist"] = f"{lighting.fog.half_distance:g}"
    return keys


@dataclass
class ConvertedWorld:
    map_name: str = ""
    worldspawn_keys: dict[str, str] = field(default_factory=dict)
    strategy: WorldStrategy = WorldStrategy.NOT_ATTEMPTED
    collision_strategy: CollisionStrategy = CollisionStrategy.NONE
    static_models: list[str] = field(default_factory=list)
    map_source: str = ""
    """Radiant .map text, when one was generated."""
    lighting_score: float = 0.0
    lighting_notes: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    confidence: float = 0.0
    ported_geometry: dict[str, Any] | None = None
    """Set when the map's own decoded surfaces were compiled into the world,
    rather than a shell reconstructed from path nodes and props."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "map_name": self.map_name,
            "worldspawn_keys": self.worldspawn_keys,
            "strategy": str(self.strategy),
            "collision_strategy": str(self.collision_strategy),
            "static_models": len(self.static_models),
            "has_map_source": bool(self.map_source),
            "lighting_score": round(self.lighting_score, 4),
            "lighting_notes": self.lighting_notes,
            "limitations": self.limitations,
            "confidence": round(self.confidence, 4),
            "ported_geometry": self.ported_geometry,
        }


class WorldConverter(IWorldConverter):
    def convert(self, asset: CodirWorld, context: ConversionContext) -> Result[ConvertedWorld]:
        findings = FindingLog()
        world = asset
        package = context.package

        out = ConvertedWorld(map_name=world.map_name or context.config.source_map)
        out.worldspawn_keys = lighting_to_worldspawn(world.lighting)
        out.static_models = list(world.static_models)

        # Set by the native world stage, which runs first, when the map's own
        # decoded surfaces were compiled instead of a reconstruction.
        plan = context.scratch.get("world_geometry")
        if plan is not None and getattr(plan, "usable", False):
            out.ported_geometry = plan.to_dict()

        self._report_limits(world, out, findings)

        # How many light-grid samples actually shipped. Read from what the world
        # backend recorded rather than assumed, so the score cannot claim a ported
        # grid for a map that fell back to the fabricated one.
        native = context.scratch.get("native_world")
        grid_samples = int(
            (getattr(native, "stats", None) or {}).get("light_grid_samples", 0)
        )

        out.lighting_score, out.lighting_notes = self._score_lighting(
            world.lighting,
            findings,
            bool(world.extras.get("world_lightmap")),
            grid_samples,
        )

        entities = package.entities if package else CodirEntityList()
        out.map_source = self._emit_map_source(world, entities, out)

        if out.ported_geometry:
            out.strategy = WorldStrategy.PORTED_GEOMETRY
            out.collision_strategy = (
                CollisionStrategy.PORTED_TRIANGLE_SOUP
                if out.ported_geometry.get("has_collision")
                else CollisionStrategy.APPROXIMATED
            )
        else:
            out.strategy = (
                WorldStrategy.HYBRID if out.map_source else WorldStrategy.STATIC_MODELS
            )
            out.collision_strategy = (
                CollisionStrategy.CLIP_BRUSHES if out.map_source
                else CollisionStrategy.XMODEL_COLLISION
            )
        out.limitations = list(world.limitations)
        out.confidence = self._confidence(world, out)

        return Result(value=out, findings=findings, confidence=out.confidence)

    # ---- honesty ---------------------------------------------------------

    def _report_limits(
        self, world: CodirWorld, out: ConvertedWorld, findings: FindingLog
    ) -> None:
        findings.emit(
            "WORLD_COMPILER_LIMITATIONS",
            Category.WORLD,
            Severity.WARNING,
            "T6 world compilation is experimental; generated world input does "
            "not establish recovery of the source architecture",
            likely_cause=(
                "OAT PR #539 provides a world backend. The current native path "
                "feeds it path-node floor approximations and placed props."
            ),
            suggested_fix=(
                "Extract original world surfaces and collision into a supported "
                "intermediate format, then validate the compiled assets and game."
            ),
            auto_repairable=False,
            confidence=1.0,
        )

        decoded = world.source_world
        buildable = bool(world.extras.get("world_mesh"))

        if out.ported_geometry:
            ported = out.ported_geometry
            carried = [
                f"{ported.get('triangle_count', 0)} triangles across "
                f"{ported.get('group_count', 0)} primitives"
            ]
            if world.extras.get("world_lightmap"):
                carried.append("the map's baked lightmap and the UVs that sample it")
            if ported.get("collision_brush_count"):
                carried.append(
                    f"{ported['collision_brush_count']} convex collision brushes"
                )
            world.note_limitation(
                "The map's own surfaces were compiled: " + ", ".join(carried)
                + ". What is not carried is the visibility tree -- one cell and no "
                "portals against the 14-103 cells a stock map has -- so the whole "
                "map draws every frame."
            )
            if decoded is not None and decoded.collision_brush_count and not ported.get(
                "collision_brush_count"
            ):
                # The gap that decides whether the map is walkable, so it is an
                # explicit warning rather than a note buried in the limitations.
                findings.emit(
                    "WORLD_COLLISION_BRUSHES_MISSING",
                    Category.COLLISION,
                    Severity.WARNING,
                    f"{decoded.collision_brush_count} source collision brushes are not "
                    "emitted, so parts of the map are visible without being solid",
                    likely_cause=(
                        "The world backend accepts only axis-aligned box brushes, and a COD "
                        "map's brushes are arbitrary convex volumes. In a compiled map those "
                        "carry most of the walls; what ships here is the collision triangle "
                        "soup, which covers terrain and complex meshes."
                    ),
                    suggested_fix=(
                        "Reconstructed floor plates are added to the collision mesh so the "
                        "map can still be walked. Faithful walls need the ClipMap writer."
                    ),
                    auto_repairable=False,
                )
            return

        if decoded is not None and decoded.usable and not buildable:
            # The interesting case now. The source world HAS been decoded, so the
            # geometry exists on disk -- it just is not what gets compiled yet.
            # Saying nothing here would leave a reader of the report unable to tell
            # a reconstructed shell from a ported one.
            summary = (
                f"{decoded.surface_count} surfaces / {decoded.triangle_count} triangles, "
                f"{decoded.collision_brush_count} collision brushes, "
                f"{decoded.primary_light_count} primary lights"
            )
            findings.emit(
                "WORLD_DECODED_NOT_BUILT",
                Category.WORLD,
                Severity.WARNING,
                "the source world was decoded but is not what gets built",
                likely_cause=(
                    f"The extracted world package holds {summary}, but the Black Ops II "
                    "world backend is still fed reconstructed floors and placed props, "
                    "so none of that geometry reaches the map."
                ),
                suggested_fix=(
                    "Nothing to do at convert time. This is the remaining write-side "
                    "work: emitting the decoded surfaces, brushes, lightmap UVs and "
                    "cells. See docs/WORLD_PORTING.md."
                ),
                auto_repairable=False,
                detail={"package": decoded.package},
            )
            world.note_limitation(
                f"The source world was decoded ({summary}) but is not yet emitted; "
                "the shell in the built map is still reconstructed, so the World score "
                "reflects the reconstruction and not the extraction."
            )
        elif not world.readable:
            findings.emit(
                "WORLD_NOT_DECODED",
                Category.WORLD,
                Severity.WARNING,
                "the source world geometry was not decoded",
                likely_cause=(
                    "This source adapter did not decode the world. What was "
                    "recovered is the entity list, the worldspawn lighting and the "
                    "static-model placements."
                ),
                suggested_fix=(
                    "Static props, materials, textures, lighting and gameplay still "
                    "port. The world shell itself has to be rebuilt or replaced."
                ),
                auto_repairable=False,
            )

    # ---- lighting --------------------------------------------------------

    def _score_lighting(
        self,
        lighting: Lighting,
        findings: FindingLog,
        lightmap_ported: bool = False,
        grid_samples: int = 0,
    ) -> tuple[float, list[str]]:
        """
        Score lighting on what was genuinely carried across.

        Each component is either exact (a worldspawn key copied verbatim) or
        absent. There is no middle ground here, which makes this one of the few
        dimensions that can be scored without guessing.
        """
        notes: list[str] = []
        parts: list[tuple[float, float]] = []

        sun_known = lighting.sun.direction.length > 1e-6 or lighting.sun.intensity != 1.0
        parts.append((1.0 if sun_known else 0.0, 3.0))
        notes.append(
            "sun direction, colour and intensity copied exactly"
            if sun_known
            else "no sun data found on worldspawn"
        )

        ambient_known = lighting.ambient_scale != 0.2 or lighting.ambient.length > 1e-6
        parts.append((1.0 if ambient_known else 0.0, 2.0))
        notes.append(
            "ambient colour and scale copied exactly"
            if ambient_known
            else "no ambient data found"
        )

        if lighting.lights:
            parts.append((1.0, 3.0))
            notes.append(f"{len(lighting.lights)} placed lights ported as entities")
        else:
            parts.append((0.0, 1.0))
            notes.append("no placed light entities in the source")

        if lighting.fog.enabled:
            parts.append((1.0, 1.0))
            notes.append("fog parameters copied exactly")
        else:
            notes.append("source had no fog")

        # Baked lighting, scored as its two halves rather than written off. It
        # used to be a flat zero on the grounds that compiler output "cannot be
        # ported" -- that was true of the tooling, not of the data.
        if lightmap_ported:
            parts.append((1.0, 1.0))
            notes.append(
                "the map's own baked lightmap is ported and the world samples it "
                "through the source's own lightmap UVs"
            )
        else:
            parts.append((0.0, 1.0))
            notes.append("the source lightmap could not be recovered")

        # The light grid is what lights models and players. Scored by which of the
        # two things it carries: where the light is (spatial), and which way it
        # comes from (directional).
        if grid_samples:
            # Spatial variation is the source's own. Directional is not there:
            # Black Ops stores 56 radiance samples per point without recording
            # their directions, so only the average crosses over. That is most of
            # the benefit and not all of it.
            parts.append((0.75, 1.0))
            notes.append(
                f"the map's own baked light grid is ported ({grid_samples} samples), so "
                "a prop is lit by the light where it stands; directional shading is "
                "absent because the source does not record its sample directions"
            )
        else:
            parts.append((0.35, 1.0))
            notes.append(
                "the light grid is a uniform ambient from worldspawn, not the source's "
                "own bake, so models and players are lit evenly wherever they stand"
            )

        if lighting.vision_file:
            notes.append(
                f"source used vision file {lighting.vision_file!r}; colour grading is "
                "not carried across automatically"
            )

        total_weight = sum(w for _, w in parts)
        score = sum(s * w for s, w in parts) / total_weight if total_weight else 0.0

        findings.emit(
            "WORLD_LIGHTING_SCORE",
            Category.LIGHTING,
            Severity.INFO,
            f"lighting match {score * 100:.0f}%",
            confidence=score,
            detail={"notes": notes},
        )
        return clamp(score), notes

    # ---- radiant .map ----------------------------------------------------

    def _emit_map_source(
        self, world: CodirWorld, entities: CodirEntityList, out: ConvertedWorld
    ) -> str:
        """
        Write a Radiant `.map` describing the map's entities and brush volumes.

        This is not a compiled world and cannot become one automatically. It is
        the exchange format a human uses to rebuild the map, and it carries the
        real data: every entity, its position, and the worldspawn lighting.
        """
        lines = [
            "// Radiant .map generated by codport.",
            f"// Source map: {world.map_name}",
            "//",
            "// This is NOT a compiled Black Ops II world. No public T6 BSP compiler",
            "// exists, so this file is an exchange format: it carries every entity,",
            "// its position and the worldspawn lighting so the map can be rebuilt.",
            "// Brush volumes referenced as \"model\" \"*N\" lived inside the source BSP",
            "// and their geometry could not be recovered; they appear here as their",
            "// entity definitions only.",
            "",
            "iwmap 4",
            "// entity 0",
            "{",
        ]

        for key, value in out.worldspawn_keys.items():
            lines.append(f'"{key}" "{value}"')
        lines.append('"classname" "worldspawn"')
        lines.append("}")

        index = 1
        for entity in entities:
            if entity.role is EntityRole.WORLDSPAWN:
                continue
            lines.append(f"// entity {index}")
            lines.append("{")
            for key, value in entity.keys.items():
                lines.append(f'"{key}" "{value}"')
            lines.append("}")
            index += 1

        lines.append("")
        return "\n".join(lines)

    def _confidence(self, world: CodirWorld, out: ConvertedWorld) -> float:
        """
        World fidelity.

        Scored on what shipped, not on what was read. Decoding the source world
        is a prerequisite for porting one, not evidence of having done it: until
        the backend consumes that geometry, the shell a player walks around in is
        still reconstructed from path nodes and placed props, and the score has to
        say so.

        This deliberately does not key off `world.readable`. Doing that would jump
        the score from 0.35 to 0.75 the moment extraction improved, for output
        that had not changed by a single vertex -- the exact class of overstatement
        this project has already had to correct once.

        Scored from what the build actually emitted rather than a fixed ceiling.
        A constant cap was wrong in both directions: it understated the port once
        the lightmap and the convex brushes began shipping, exactly as it would
        have overstated it before they did.

        The parts, and what each is worth:

        * the map's own surfaces compiled -- the architecture itself
        * its baked lightmap, and the UVs that sample it
        * its convex collision brushes, which are what make walls solid
        * the props the world places, at their own positions, orientations,
          scales and cull distances, under a real AABB tree so that they cull in
          groups rather than one instance at a time

        What is still missing is PORTALS. There is one cell against the 14-103 a
        stock map carries, so world surfaces are frustum-culled but never
        occluded: standing in a corridor still draws the rooms behind its walls.
        That is why this does not reach 1.0.
        """
        if not (out.ported_geometry or world.extras.get("world_mesh")):
            return 0.35 if out.static_models else 0.2

        ported = out.ported_geometry or {}
        score = 0.60

        # Only counts when a lightmap was actually registered to ship.
        if world.extras.get("world_lightmap"):
            score += 0.12

        # Brushes carry the walls; the triangle soup alone is terrain and floors.
        if ported.get("collision_brush_count") or ported.get("has_brushes"):
            score += 0.16

        return min(score, 0.88)


def write_map_source(converted: ConvertedWorld, workspace: Any) -> Path | None:
    if not converted.map_source:
        return None
    path = workspace.bo2 / f"{converted.map_name or 'map'}.map"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(converted.map_source, encoding="utf-8")
    return path


def world_dimension(converted: ConvertedWorld) -> Dimension:
    return Dimension(
        name="World",
        score=converted.confidence,
        weight=3.0,
        measured=True,
        notes=converted.limitations,
    )
