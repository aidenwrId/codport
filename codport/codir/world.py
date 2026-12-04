"""
CODIR world: geometry, collision and lighting.

This is the part of a map port with the hardest ceiling, and the code says so
rather than pretending otherwise.

A compiled COD map is three linked assets: `GfxWorld` (what you see),
`ClipMap`/`ComWorld` (what you collide with) and `MapEnts` (what runs). The
first two are compiler output. Black Ops II never received official mod tools,
and no public T6 BSP compiler exists, so **codport cannot author a BO2
GfxWorld or ClipMap**. Anything claiming otherwise is fabricating.

What it can do, and what this module is built around:

  * read the source world's parameters (sun, fog, ambient, sky, portals,
    surface inventory) and carry them as *data*,
  * re-express visible world geometry as static xmodels, which BO2 loads
    happily and which the Linker can build,
  * emit a Radiant `.map` describing brush volumes for clip, so collision can
    be rebuilt if the user has a compiler in their own workflow,
  * translate lighting into worldspawn keys and light entities, which BO2 does
    read at runtime.

`WorldStrategy` records which of those was used, and the fidelity report scores
the world dimension against it instead of against an impossible ideal.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from codport.codir.common import Bounds, CodirAsset, Vec3


class WorldStrategy(enum.StrEnum):
    """How the world geometry was carried across."""

    NOT_ATTEMPTED = "not_attempted"
    STATIC_MODELS = "static_models"
    """Visible geometry emitted as xmodels. The only fully automatic route."""
    MAP_SOURCE = "map_source"
    """A Radiant .map was written for the user to compile themselves."""
    HYBRID = "hybrid"
    """Models for visuals plus a .map for clip volumes. The default."""
    PORTED_GEOMETRY = "ported_geometry"
    """The source map's own decoded surfaces were compiled into the world. The
    architecture is real; its baked lighting and visibility are not."""


class CollisionStrategy(enum.StrEnum):
    NONE = "none"
    XMODEL_COLLISION = "xmodel_collision"
    """Per-model collision LOD. Works for props; script_models are not solid
    to players by default, which is a known BO2 limitation."""
    CLIP_BRUSHES = "clip_brushes"
    """Emitted into the .map as playerclip/weaponclip brushes."""
    APPROXIMATED = "approximated"
    """Boxes generated from bounds where the source collision could not be
    read exactly."""
    PORTED_TRIANGLE_SOUP = "ported_triangle_soup"
    """The source map's own collision triangle soup was compiled. Faithful where
    the source used triangles -- terrain, patches, complex meshes -- but the
    source's convex brushes are not carried, and in a COD map those are most of
    the walls, so parts of the shell are visible without being solid."""


@dataclass(slots=True)
class Fog:
    enabled: bool = False
    start_distance: float = 0.0
    half_distance: float = 0.0
    color: Vec3 = field(default_factory=Vec3)
    max_opacity: float = 1.0
    sun_fog_enabled: bool = False
    sun_color: Vec3 = field(default_factory=Vec3)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "start_distance": self.start_distance,
            "half_distance": self.half_distance,
            "color": self.color.to_list(),
            "max_opacity": self.max_opacity,
            "sun_fog_enabled": self.sun_fog_enabled,
            "sun_color": self.sun_color.to_list(),
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "Fog":
        if not d:
            return cls()
        return cls(
            enabled=d.get("enabled", False),
            start_distance=d.get("start_distance", 0.0),
            half_distance=d.get("half_distance", 0.0),
            color=Vec3.parse(d.get("color")),
            max_opacity=d.get("max_opacity", 1.0),
            sun_fog_enabled=d.get("sun_fog_enabled", False),
            sun_color=Vec3.parse(d.get("sun_color")),
        )


@dataclass(slots=True)
class SunLight:
    """
    The dominant directional light.

    Every COD engine from IW3 on stores this on worldspawn in compatible keys,
    which makes it one of the few lighting properties that ports exactly.
    """

    direction: Vec3 = field(default_factory=Vec3)
    color: Vec3 = field(default_factory=lambda: Vec3(1.0, 1.0, 1.0))
    intensity: float = 1.0
    diffuse_fraction: float = 0.5
    diffuse_color: Vec3 = field(default_factory=lambda: Vec3(1.0, 1.0, 1.0))
    radiosity: float = 1.0
    shadow_enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction.to_list(),
            "color": self.color.to_list(),
            "intensity": self.intensity,
            "diffuse_fraction": self.diffuse_fraction,
            "diffuse_color": self.diffuse_color.to_list(),
            "radiosity": self.radiosity,
            "shadow_enabled": self.shadow_enabled,
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "SunLight":
        if not d:
            return cls()
        return cls(
            direction=Vec3.parse(d.get("direction")),
            color=Vec3.parse(d.get("color")) if d.get("color") else Vec3(1, 1, 1),
            intensity=d.get("intensity", 1.0),
            diffuse_fraction=d.get("diffuse_fraction", 0.5),
            diffuse_color=Vec3.parse(d.get("diffuse_color")) if d.get("diffuse_color") else Vec3(1, 1, 1),
            radiosity=d.get("radiosity", 1.0),
            shadow_enabled=d.get("shadow_enabled", True),
        )


class LightType(enum.StrEnum):
    OMNI = "omni"
    SPOT = "spot"
    DIRECTIONAL = "directional"
    AMBIENT = "ambient"


@dataclass(slots=True)
class PointLight:
    """A placed light, from either the light entity list or the light grid."""

    name: str = ""
    type: LightType = LightType.OMNI
    origin: Vec3 = field(default_factory=Vec3)
    direction: Vec3 = field(default_factory=Vec3)
    color: Vec3 = field(default_factory=lambda: Vec3(1.0, 1.0, 1.0))
    intensity: float = 1.0
    radius: float = 0.0
    cone_inner: float = 0.0
    cone_outer: float = 0.0
    casts_shadow: bool = False
    exponent: float = 1.0

    @property
    def luminance(self) -> float:
        """Rec. 709 luma, scaled by intensity. Used for the lighting score."""
        return self.intensity * (
            0.2126 * self.color.x + 0.7152 * self.color.y + 0.0722 * self.color.z
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "type": str(self.type),
            "origin": self.origin.to_list(),
            "direction": self.direction.to_list(),
            "color": self.color.to_list(),
            "intensity": self.intensity,
            "radius": self.radius,
            "cone_inner": self.cone_inner,
            "cone_outer": self.cone_outer,
            "casts_shadow": self.casts_shadow,
            "exponent": self.exponent,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PointLight":
        return cls(
            name=d.get("name", ""),
            type=LightType(d.get("type", "omni")),
            origin=Vec3.parse(d.get("origin")),
            direction=Vec3.parse(d.get("direction")),
            color=Vec3.parse(d.get("color")) if d.get("color") else Vec3(1, 1, 1),
            intensity=d.get("intensity", 1.0),
            radius=d.get("radius", 0.0),
            cone_inner=d.get("cone_inner", 0.0),
            cone_outer=d.get("cone_outer", 0.0),
            casts_shadow=d.get("casts_shadow", False),
            exponent=d.get("exponent", 1.0),
        )


@dataclass(slots=True)
class Lighting:
    """Everything that determines how the map looks lit."""

    sun: SunLight = field(default_factory=SunLight)
    ambient: Vec3 = field(default_factory=lambda: Vec3(0.2, 0.2, 0.2))
    ambient_scale: float = 1.0
    exposure: float = 4.0
    fog: Fog = field(default_factory=Fog)
    lights: list[PointLight] = field(default_factory=list)
    vision_file: str = ""
    """The source's vision/colour-grading file name, if any."""
    sky_model: str = ""
    sky_material: str = ""

    def average_luminance(self) -> float:
        if not self.lights:
            return self.sun.intensity
        return sum(l.luminance for l in self.lights) / len(self.lights)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sun": self.sun.to_dict(),
            "ambient": self.ambient.to_list(),
            "ambient_scale": self.ambient_scale,
            "exposure": self.exposure,
            "fog": self.fog.to_dict(),
            "lights": [l.to_dict() for l in self.lights],
            "light_count": len(self.lights),
            "vision_file": self.vision_file,
            "sky_model": self.sky_model,
            "sky_material": self.sky_material,
            "average_luminance": self.average_luminance(),
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "Lighting":
        if not d:
            return cls()
        return cls(
            sun=SunLight.from_dict(d.get("sun")),
            ambient=Vec3.parse(d.get("ambient")) if d.get("ambient") else Vec3(0.2, 0.2, 0.2),
            ambient_scale=d.get("ambient_scale", 1.0),
            exposure=d.get("exposure", 4.0),
            fog=Fog.from_dict(d.get("fog")),
            lights=[PointLight.from_dict(x) for x in d.get("lights", [])],
            vision_file=d.get("vision_file", ""),
            sky_model=d.get("sky_model", ""),
            sky_material=d.get("sky_material", ""),
        )


@dataclass(slots=True)
class SourceWorld:
    """
    A decoded source world, as extracted by the world dumpers.

    This is the thing that was missing. Before it existed the only honest answer
    to "what was this map made of" was the entity list, so a port could place the
    props a map contains but had to guess at the map itself. `package` points at
    the extracted world package; the counts here are a summary for reporting and
    for the fidelity denominator, and the geometry itself stays on disk because a
    map's vertex buffer is tens of megabytes and nothing gains by loading it into
    CODIR.
    """

    package: str = ""
    """Directory holding the extracted world package."""

    vertex_count: int = 0
    index_count: int = 0
    surface_count: int = 0
    triangle_count: int = 0
    static_model_count: int = 0
    brush_model_count: int = 0
    cell_count: int = 0
    portal_count: int = 0
    material_count: int = 0
    model_count: int = 0

    lightmap_count: int = 0
    lightmap_shapes: list[str] = field(default_factory=list)
    """e.g. "primary=1024x2048" -- the atlas sizes, which decide whether baked
    lighting can be carried across or has to be repacked."""

    light_grid_entries: int = 0
    primary_light_count: int = 0

    collision_brush_count: int = 0
    collision_brush_side_count: int = 0
    collision_plane_count: int = 0
    collision_triangle_count: int = 0
    collision_material_count: int = 0

    problems: list[str] = field(default_factory=list)
    """Structural problems found while validating the package. Non-empty means
    the extraction is not trustworthy and must not be treated as ported data."""

    @property
    def usable(self) -> bool:
        """True when a world was decoded and survived validation."""
        return self.surface_count > 0 and self.vertex_count > 0 and not self.problems

    @property
    def has_collision(self) -> bool:
        return self.collision_brush_count > 0 or self.collision_triangle_count > 0

    @property
    def has_baked_lighting(self) -> bool:
        return self.lightmap_count > 0 or self.light_grid_entries > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "package": self.package,
            "vertex_count": self.vertex_count,
            "index_count": self.index_count,
            "surface_count": self.surface_count,
            "triangle_count": self.triangle_count,
            "static_model_count": self.static_model_count,
            "brush_model_count": self.brush_model_count,
            "cell_count": self.cell_count,
            "portal_count": self.portal_count,
            "material_count": self.material_count,
            "model_count": self.model_count,
            "lightmap_count": self.lightmap_count,
            "lightmap_shapes": self.lightmap_shapes,
            "light_grid_entries": self.light_grid_entries,
            "primary_light_count": self.primary_light_count,
            "collision_brush_count": self.collision_brush_count,
            "collision_brush_side_count": self.collision_brush_side_count,
            "collision_plane_count": self.collision_plane_count,
            "collision_triangle_count": self.collision_triangle_count,
            "collision_material_count": self.collision_material_count,
            "problems": self.problems,
            "usable": self.usable,
            "has_collision": self.has_collision,
            "has_baked_lighting": self.has_baked_lighting,
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "SourceWorld | None":
        if not d:
            return None
        known = {f for f in cls.__slots__ if f not in ("problems", "lightmap_shapes")}
        obj = cls(**{k: v for k, v in d.items() if k in known})
        obj.problems = list(d.get("problems") or [])
        obj.lightmap_shapes = list(d.get("lightmap_shapes") or [])
        return obj


@dataclass(slots=True)
class WorldSurfaceStats:
    """Inventory of what the source world was made of."""

    surface_count: int = 0
    triangle_count: int = 0
    vertex_count: int = 0
    material_count: int = 0
    static_model_count: int = 0
    brush_model_count: int = 0
    portal_count: int = 0
    cell_count: int = 0
    reflection_probe_count: int = 0
    light_grid_present: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "surface_count": self.surface_count,
            "triangle_count": self.triangle_count,
            "vertex_count": self.vertex_count,
            "material_count": self.material_count,
            "static_model_count": self.static_model_count,
            "brush_model_count": self.brush_model_count,
            "portal_count": self.portal_count,
            "cell_count": self.cell_count,
            "reflection_probe_count": self.reflection_probe_count,
            "light_grid_present": self.light_grid_present,
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "WorldSurfaceStats":
        if not d:
            return cls()
        return cls(**{k: v for k, v in d.items() if k in cls.__slots__})


@dataclass
class CodirWorld(CodirAsset):
    """
    The map world.

    `readable` is the honest flag: for most source games the GfxWorld's binary
    layout is not fully understood by any public tool, so only the parts
    exposed through mapents and worldspawn can be recovered. When `readable`
    is False, the world dimension of the fidelity report is capped and the UI
    explains why instead of showing a made-up percentage.
    """

    kind: str = "world"

    map_name: str = ""
    bounds: Bounds = field(default_factory=Bounds)
    lighting: Lighting = field(default_factory=Lighting)
    stats: WorldSurfaceStats = field(default_factory=WorldSurfaceStats)

    readable: bool = False
    """True only when world geometry was actually decoded, not inferred."""

    source_world: SourceWorld | None = None
    """The decoded source world, when one was extracted. `readable` follows this:
    it is never set from an inference."""

    strategy: WorldStrategy = WorldStrategy.NOT_ATTEMPTED
    collision_strategy: CollisionStrategy = CollisionStrategy.NONE

    static_models: list[str] = field(default_factory=list)
    """Names of xmodels the world places. These are real dependencies."""

    world_model_names: list[str] = field(default_factory=list)
    """Names of xmodels generated from world geometry by the converter."""

    limitations: list[str] = field(default_factory=list)
    """Plain-language reasons the world cannot be a perfect port."""

    def note_limitation(self, text: str) -> None:
        if text not in self.limitations:
            self.limitations.append(text)

    def to_dict(self) -> dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "map_name": self.map_name,
                "bounds": self.bounds.to_dict(),
                "lighting": self.lighting.to_dict(),
                "stats": self.stats.to_dict(),
                "readable": self.readable,
                "strategy": str(self.strategy),
                "collision_strategy": str(self.collision_strategy),
                "static_models": self.static_models,
                "world_model_names": self.world_model_names,
                "limitations": self.limitations,
                "source_world": self.source_world.to_dict() if self.source_world else None,
            }
        )
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CodirWorld":
        w = cls()
        w.load_base(d)
        w.map_name = d.get("map_name", "")
        w.bounds = Bounds.from_dict(d.get("bounds"))
        w.lighting = Lighting.from_dict(d.get("lighting"))
        w.stats = WorldSurfaceStats.from_dict(d.get("stats"))
        w.readable = d.get("readable", False)
        w.strategy = WorldStrategy(d.get("strategy", "not_attempted"))
        w.collision_strategy = CollisionStrategy(d.get("collision_strategy", "none"))
        w.static_models = list(d.get("static_models") or [])
        w.world_model_names = list(d.get("world_model_names") or [])
        w.limitations = list(d.get("limitations") or [])
        w.source_world = SourceWorld.from_dict(d.get("source_world"))
        return w


#: worldspawn keys that carry lighting, spelled the same way from IW3 to T6.
WORLDSPAWN_LIGHT_KEYS: dict[str, str] = {
    "sundirection": "sun.direction",
    "suncolor": "sun.color",
    "sunlight": "sun.intensity",
    "sundiffusecolor": "sun.diffuse_color",
    "diffusefraction": "sun.diffuse_fraction",
    "sunradiosity": "sun.radiosity",
    "ambient": "ambient_scale",
    "_color": "ambient",
    "exposure": "exposure",
    "skyboxmodel": "sky_model",
    "northyaw": "north_yaw",
}


def lighting_from_worldspawn(keys: dict[str, str]) -> Lighting:
    """
    Build CODIR lighting from a worldspawn key set.

    This is exact, not approximate: these keys are read by the engine at
    runtime in every generation, so writing them back into a BO2 worldspawn
    reproduces the source's sun and ambient faithfully.
    """
    lit = Lighting()
    lit.sun.direction = Vec3.parse(keys.get("sundirection"))
    if c := keys.get("suncolor"):
        lit.sun.color = Vec3.parse(c)
    lit.sun.intensity = _f(keys.get("sunlight"), 1.0)
    if c := keys.get("sundiffusecolor"):
        lit.sun.diffuse_color = Vec3.parse(c)
    lit.sun.diffuse_fraction = _f(keys.get("diffusefraction"), 0.5)
    lit.sun.radiosity = _f(keys.get("sunradiosity"), 1.0)
    lit.ambient_scale = _f(keys.get("ambient"), 0.2)
    if c := keys.get("_color"):
        lit.ambient = Vec3.parse(c)
    lit.exposure = _f(keys.get("exposure"), 4.0)
    lit.sky_model = keys.get("skyboxmodel", "")

    lit.fog.enabled = "fogcolor" in keys or "fog_color" in keys
    if lit.fog.enabled:
        lit.fog.color = Vec3.parse(keys.get("fogcolor") or keys.get("fog_color"))
        lit.fog.start_distance = _f(keys.get("fognear") or keys.get("fog_start"), 0.0)
        lit.fog.half_distance = _f(keys.get("foghalfdist") or keys.get("fog_half_dist"), 0.0)
    return lit


def _f(text: str | None, default: float) -> float:
    try:
        return float(text)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
