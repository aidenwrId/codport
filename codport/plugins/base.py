"""
Source plugin contract.

One plugin per Call of Duty generation. A plugin's entire job is to turn that
game's files into CODIR; it knows nothing about Black Ops II and must never
import from `codport.bo2`. That constraint is what the architecture is for --
adding Ghosts support later must not require touching the BO2 backend.

A plugin supplies:

    detection weight        how confident it is about a given input
    extraction              source files -> extracted/ (never modifies input)
    ingestion               extracted/ -> CODIR
    script API mapping      this engine's builtins -> normalised operations
    quirks                  scale, axis and convention differences
    capabilities            an honest statement of what it can and cannot read

`capabilities()` is not documentation. The UI reads it to decide which pipeline
stages to offer, so a plugin that overstates itself produces a conversion that
fails late instead of a clear message up front.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.codir.asset import CodirPackage
from codport.core.errors import FindingLog
from codport.core.interfaces import Result


@dataclass
class PluginCapabilities:
    """
    What this plugin can genuinely recover, per asset class.

    Values are one of:
        "full"      decoded completely
        "partial"   decoded, with known losses
        "metadata"  name and references only; no payload
        "none"      not recoverable at all
    """

    fastfiles: str = "none"
    models: str = "none"
    materials: str = "none"
    images: str = "none"
    entities: str = "none"
    scripts: str = "none"
    world: str = "none"
    collision: str = "none"
    lighting: str = "none"
    fx: str = "none"
    sounds: str = "none"
    animations: str = "none"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fastfiles": self.fastfiles,
            "models": self.models,
            "materials": self.materials,
            "images": self.images,
            "entities": self.entities,
            "scripts": self.scripts,
            "world": self.world,
            "collision": self.collision,
            "lighting": self.lighting,
            "fx": self.fx,
            "sounds": self.sounds,
            "animations": self.animations,
            "notes": self.notes,
        }

    def usable(self) -> bool:
        """Can this plugin produce anything worth converting?"""
        return any(
            v not in ("none",)
            for v in (self.models, self.materials, self.entities, self.scripts)
        )


@dataclass
class EngineQuirks:
    """
    Conventions that differ from BO2 and must be corrected on the way in.

    CODIR is always in BO2's convention -- inches, Z-up, right-handed -- so
    anything listed here is applied at parse time and recorded, never left for
    a later stage to guess at.
    """

    unit_scale: float = 1.0
    """Multiplier to reach COD inches. 1.0 for every IW/Treyarch title."""
    flip_axis: str = ""
    """"" | "x" | "y" | "z" -- axis to negate, for engines that differ."""
    normals_inverted: bool = False
    uv_v_flipped: bool = False
    angles_order: str = "pitch_yaw_roll"
    notes: list[str] = field(default_factory=list)

    @property
    def needs_transform(self) -> bool:
        return (
            self.unit_scale != 1.0
            or bool(self.flip_axis)
            or self.normals_inverted
            or self.uv_v_flipped
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "unit_scale": self.unit_scale,
            "flip_axis": self.flip_axis,
            "normals_inverted": self.normals_inverted,
            "uv_v_flipped": self.uv_v_flipped,
            "angles_order": self.angles_order,
            "needs_transform": self.needs_transform,
            "notes": self.notes,
        }


class SourcePlugin(abc.ABC):
    """Base class for every source-game plugin."""

    #: OAT-style engine tag: iw3, t4, iw4, t5, iw5, t6, t7, ...
    engine: str = ""
    label: str = ""
    #: Higher wins when two plugins both claim an input.
    priority: int = 0

    # ---- description -----------------------------------------------------

    @abc.abstractmethod
    def capabilities(self) -> PluginCapabilities:
        ...

    def quirks(self) -> EngineQuirks:
        """Default: this engine already matches BO2's conventions."""
        return EngineQuirks()

    # ---- detection -------------------------------------------------------

    def claims(self, engine: str) -> bool:
        return engine == self.engine

    # ---- work ------------------------------------------------------------

    @abc.abstractmethod
    def extract(
        self,
        source: Path,
        destination: Path,
        context: Any,
    ) -> Result[Path]:
        """
        Get the source's assets onto disk under `destination`.

        Must not modify anything under `source`. Returns the directory that
        `ingest` should be pointed at.
        """

    @abc.abstractmethod
    def ingest(self, extracted: Path, context: Any) -> Result[CodirPackage]:
        """Turn extracted files into CODIR."""

    # ---- script translation data ----------------------------------------

    def script_api_map(self) -> dict[str, str]:
        """
        This engine's script identifiers that differ in BO2.

        Maps source name -> BO2 name. An empty string as the value means "no
        BO2 equivalent"; the translator then flags the call rather than
        emitting something that will not run.
        """
        return {}

    def script_include_map(self) -> dict[str, str]:
        """Source include path -> BO2 include path."""
        return {}

    def script_path_rules(self) -> tuple[tuple[str, str], ...]:
        """
        Directory moves between this engine's script tree and BO2's.

        Path prefix -> replacement, longest match wins. Unlike
        `script_include_map` this is structural rather than per-script: it is
        what decides where a converted script is *written in the zone*, and so
        whether the engine ever calls it. See `codport.gsc.script_paths`.
        """
        return ()

    def script_bootstraps(self, gamemode: str) -> tuple[Any, ...]:
        """
        This engine's framework loader call, and BO2's equivalent.

        One source call can become several destination calls in different
        places, which is why it is not an include-map entry. See
        `codport.gsc.bootstrap`.
        """
        return ()

    def entity_classname_map(self) -> dict[str, str]:
        """Source classname -> BO2 classname, where a rename is known."""
        return {}

    # ---- helpers ---------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "label": self.label,
            "capabilities": self.capabilities().to_dict(),
            "quirks": self.quirks().to_dict(),
            "api_map_entries": len(self.script_api_map()),
            "entity_map_entries": len(self.entity_classname_map()),
        }

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.engine}>"


class PluginRegistry:
    """
    Holds the available plugins and picks one for a detected engine.

    Deliberately not automatic import-scanning: an explicit registration list
    means a broken plugin is a clear ImportError at startup rather than a
    silently missing game.
    """

    def __init__(self) -> None:
        self._plugins: list[SourcePlugin] = []

    def register(self, plugin: SourcePlugin) -> SourcePlugin:
        self._plugins.append(plugin)
        self._plugins.sort(key=lambda p: -p.priority)
        return plugin

    def for_engine(self, engine: str) -> SourcePlugin | None:
        for p in self._plugins:
            if p.claims(engine):
                return p
        return None

    def all(self) -> list[SourcePlugin]:
        return list(self._plugins)

    def engines(self) -> list[str]:
        return sorted({p.engine for p in self._plugins if p.engine})

    def describe(self) -> list[dict[str, Any]]:
        return [p.describe() for p in self._plugins]

    def __len__(self) -> int:
        return len(self._plugins)


def empty_result(message: str, code: str = "PLUGIN_UNAVAILABLE") -> Result[Any]:
    """A failed Result carrying one explanatory finding."""
    from codport.core.errors import Category, Severity

    log = FindingLog()
    log.emit(code, Category.EXTRACTION, Severity.FATAL, message)
    return Result(value=None, findings=log, confidence=0.0)
