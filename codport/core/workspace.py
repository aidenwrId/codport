"""
Project workspace and project.json.

A conversion is a *project*, not a one-shot command. Every stage writes its
output to a fixed place so that a run can be inspected, resumed, diffed against
a previous run, or handed to someone else.

    <project>/
        source/       a copy of (or link to) what the user selected. Read-only.
        extracted/    raw output of the source plugin's extractor
        normalized/   CODIR json -- the neutral representation
        converted/    per-asset BO2 candidates before they are laid out
        bo2/          the OAT zone project: zone_source/ + zone_raw/
          models/ materials/ textures/ scripts/ fx/ sounds/
        logs/         every external tool invocation, verbatim
        reports/      analysis, fidelity, diff, validation
        project.json  everything needed to reproduce the run

The original source files are never modified. Extraction always reads from the
user's install path and writes into `extracted/`.
"""

from __future__ import annotations

import enum
import json
import shutil
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from codport.version import __version__


class Profile(enum.StrEnum):
    """Conversion presets (spec section 26)."""

    FULL_PORT = "full"
    VISUAL_ONLY = "visual"
    GAMEPLAY_ONLY = "gameplay"
    ASSETS_ONLY = "assets"
    ZOMBIES = "zombies"
    MULTIPLAYER = "multiplayer"
    CAMPAIGN = "campaign"
    CUSTOM_MAP = "custom"

    @property
    def label(self) -> str:
        return {
            Profile.FULL_PORT: "Full Port",
            Profile.VISUAL_ONLY: "Visual Only",
            Profile.GAMEPLAY_ONLY: "Gameplay Only",
            Profile.ASSETS_ONLY: "Assets Only",
            Profile.ZOMBIES: "Zombies",
            Profile.MULTIPLAYER: "Multiplayer",
            Profile.CAMPAIGN: "Campaign",
            Profile.CUSTOM_MAP: "Custom Map",
        }[self]


#: Which converters each profile turns on.
#: Keys match the converter registry names in codport.convert.pipeline.
PROFILE_CONVERTERS: dict[Profile, set[str]] = {
    Profile.FULL_PORT: {
        "images", "materials", "models", "world", "collision",
        "lighting", "fx", "sounds", "entities", "scripts",
    },
    Profile.VISUAL_ONLY: {"images", "materials", "models", "world", "lighting", "fx"},
    Profile.GAMEPLAY_ONLY: {"entities", "scripts", "collision", "sounds"},
    Profile.ASSETS_ONLY: {"images", "materials", "models"},
    Profile.ZOMBIES: {
        "images", "materials", "models", "world", "collision",
        "lighting", "fx", "sounds", "entities", "scripts",
    },
    Profile.MULTIPLAYER: {
        "images", "materials", "models", "world", "collision",
        "lighting", "fx", "sounds", "entities", "scripts",
    },
    Profile.CAMPAIGN: {
        "images", "materials", "models", "world", "collision",
        "lighting", "fx", "sounds", "entities", "scripts",
    },
    Profile.CUSTOM_MAP: {
        "images", "materials", "models", "world", "collision",
        "lighting", "fx", "sounds", "entities", "scripts",
    },
}

#: Game-mode hint that a profile implies, used when generating BO2 scripts.
PROFILE_GAMEMODE: dict[Profile, str] = {
    Profile.ZOMBIES: "zm",
    Profile.MULTIPLAYER: "mp",
    Profile.CAMPAIGN: "sp",
}


@dataclass(slots=True)
class Override:
    """
    One manual instruction that outranks whatever the converters decided.

    Kept flat and data-only so the whole set round-trips through project.json
    and can be edited by hand.
    """

    kind: str
    """What is being overridden: asset|material|texture|shader|sound|fx|entity|
    script_function|transform|collision|lod|animation|dependency"""
    target: str
    """The source asset name the override applies to."""
    action: str
    """replace|remap|ignore|force|set"""
    value: Any = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class BuildSettings:
    package_as: str = "usermap"
    """
    How the output is packaged, which decides how the game loads it.

    "usermap" -- `usermaps/<map>/<map>.ff`, zone named after the map. This is
        how Black Ops II loads a custom MAP: it becomes selectable and
        launchable by name. Requires real world assets.

    "mod" -- `mods/<folder>/mod.ff`, zone named "mod". An asset library that
        overlays whatever map is running. Correct when there is no compiled
        world to load.

    The two are not interchangeable, and picking the wrong one is the
    difference between a map you can select and a mod that appears to do
    nothing.
    """

    zone_name: str = "mod"
    """
    Plutonium loads mods/<folder>/mod.ff and asks the engine for "fastfile mod".
    A fastfile embeds its own zone name; a mismatch hangs the game on a black
    screen with nothing in the log. Changing this is almost always wrong.
    """
    link_against_common: bool = True
    """Resolve shared technique sets from the game's own common_*.ff by
    reference rather than embedding rebuilt copies (which override the game
    globally and black-screen the menu)."""
    loose_iwi: bool = True
    """Also ship textures as loose .iwi next to the mod, which is how working
    BO2 map mods do it."""
    native_world: bool = True
    """
    Compile real Black Ops II world assets (GfxWorld/clipMap_t/ComWorld/
    GameWorldMp) instead of shipping an asset library.

    This is what makes the output a loadable MAP rather than a collection of
    models. Needs the world-capable Linker; without it the build reports that
    and does not silently produce something unplayable.
    """
    allow_collision_fallback: bool = False
    """
    Fall back to stock collision primitives if native compilation fails.

    Off by default and never automatic: a silent downgrade from "a real map" to
    "invisible boxes" is exactly the kind of surprise this tool exists to avoid.
    """
    port_shaders: bool = True
    """
    Draw a Black Ops model material with Black Ops' own shaders, translated and compiled
    (codport.convert.shader_port), when every pass carries and agrees with Black Ops offline;
    otherwise the matched Black Ops II technique set.
    """
    max_repair_iterations: int = 4
    confidence_threshold: float = 0.75
    install_to_plutonium: bool = False
    mod_folder_name: str = ""
    output_map: str = ""
    """
    The name the port is built and installed under, when not the source map's own. Plutonium keeps a
    custom map in `usermaps/<name>` and loads it by that name, so a zombies map built for multiplayer
    beside its zombies port (Coast) needs one of its own: same name, one install replaced the other.
    """

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ValidationSettings:
    fail_on_missing_assets: bool = True
    fail_on_script_errors: bool = True
    check_bo2_limits: bool = True
    run_gsc_tool: bool = True
    max_verts_per_lod: int = 65535
    max_faces_per_surface: int = 65535

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ProjectConfig:
    """The machine-readable project file (spec section 29)."""

    name: str = "untitled"
    created: float = field(default_factory=time.time)
    modified: float = field(default_factory=time.time)
    tool_version: str = __version__

    source_path: str = ""
    source_game: str = ""
    source_game_confidence: float = 0.0
    source_map: str = ""
    source_map_type: str = ""
    source_platform: str = "pc"
    destination_game: str = "t6"

    profile: str = str(Profile.FULL_PORT)
    enabled_converters: list[str] = field(default_factory=list)
    preserve_source_style: bool = True

    overrides: list[Override] = field(default_factory=list)
    asset_replacements: dict[str, str] = field(default_factory=dict)
    material_mappings: dict[str, str] = field(default_factory=dict)
    script_mappings: dict[str, str] = field(default_factory=dict)
    ignored_assets: list[str] = field(default_factory=list)

    build: BuildSettings = field(default_factory=BuildSettings)
    validation: ValidationSettings = field(default_factory=ValidationSettings)

    def profile_enum(self) -> Profile:
        try:
            return Profile(self.profile)
        except ValueError:
            return Profile.FULL_PORT

    def converters(self) -> set[str]:
        if self.enabled_converters:
            return set(self.enabled_converters)
        return set(PROFILE_CONVERTERS[self.profile_enum()])

    def effective_zone_name(self) -> str:
        """
        The name the fastfile is actually built under.

        A usermap's zone MUST be the map name -- the engine requests the
        fastfile by map name and a mismatch means it is never found. A mod's
        zone must be "mod", because Plutonium requests "mod".
        """
        if self.build.package_as == "usermap" and self.output_map_name():
            return self.output_map_name()
        return self.build.zone_name

    def output_map_name(self) -> str:
        """The map's name in Black Ops II: `build.output_map`, else the source map's (codport.core.workspace)."""
        return self.build.output_map or self.source_map

    def gamemode(self) -> str:
        explicit = PROFILE_GAMEMODE.get(self.profile_enum())
        if explicit:
            return explicit
        t = (self.source_map_type or "").lower()
        if "zombie" in t or t == "zm":
            return "zm"
        if t in ("sp", "campaign"):
            return "sp"
        return "mp"

    def overrides_for(self, kind: str, target: str) -> list[Override]:
        return [o for o in self.overrides if o.kind == kind and o.target == target]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "created": self.created,
            "modified": self.modified,
            "tool_version": self.tool_version,
            "source": {
                "path": self.source_path,
                "game": self.source_game,
                "game_confidence": self.source_game_confidence,
                "map": self.source_map,
                "map_type": self.source_map_type,
                "platform": self.source_platform,
            },
            "destination_game": self.destination_game,
            "conversion": {
                "profile": self.profile,
                # Only the EXPLICIT override is persisted, never the set derived
                # from the profile. Writing the derived set froze it into the
                # project on first save, so the profile became inert -- changing
                # it, or fixing what a profile means, then had no effect on any
                # project that already existed.
                "enabled_converters": sorted(self.enabled_converters),
                "preserve_source_style": self.preserve_source_style,
            },
            "overrides": [o.to_dict() for o in self.overrides],
            "asset_replacements": self.asset_replacements,
            "material_mappings": self.material_mappings,
            "script_mappings": self.script_mappings,
            "ignored_assets": self.ignored_assets,
            "build": self.build.to_dict(),
            "validation": self.validation.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProjectConfig":
        src = data.get("source", {})
        conv = data.get("conversion", {})
        cfg = cls(
            name=data.get("name", "untitled"),
            created=data.get("created", time.time()),
            modified=data.get("modified", time.time()),
            tool_version=data.get("tool_version", __version__),
            source_path=src.get("path", ""),
            source_game=src.get("game", ""),
            source_game_confidence=src.get("game_confidence", 0.0),
            source_map=src.get("map", ""),
            source_map_type=src.get("map_type", ""),
            source_platform=src.get("platform", "pc"),
            destination_game=data.get("destination_game", "t6"),
            profile=conv.get("profile", str(Profile.FULL_PORT)),
            enabled_converters=list(conv.get("enabled_converters") or []),
            preserve_source_style=conv.get("preserve_source_style", True),
            asset_replacements=dict(data.get("asset_replacements") or {}),
            material_mappings=dict(data.get("material_mappings") or {}),
            script_mappings=dict(data.get("script_mappings") or {}),
            ignored_assets=list(data.get("ignored_assets") or []),
        )
        cfg.overrides = [Override(**o) for o in (data.get("overrides") or [])]
        if b := data.get("build"):
            cfg.build = BuildSettings(**{k: v for k, v in b.items() if k in BuildSettings.__annotations__})
        if v := data.get("validation"):
            cfg.validation = ValidationSettings(
                **{k: val for k, val in v.items() if k in ValidationSettings.__annotations__}
            )
        return cfg


#: Fixed subdirectory layout. Order matters only for creation.
SUBDIRS: tuple[str, ...] = (
    "source",
    "extracted",
    "normalized",
    "converted",
    "bo2/zone_source",
    "bo2/zone_raw",
    "bo2/models",
    "bo2/materials",
    "bo2/textures",
    "bo2/scripts",
    "bo2/fx",
    "bo2/sounds",
    "logs",
    "reports",
)


class Workspace:
    """Owns the directory layout and project.json."""

    CONFIG_NAME = "project.json"

    def __init__(self, root: Path, config: ProjectConfig | None = None) -> None:
        self.root = Path(root).resolve()
        self.config = config or ProjectConfig(name=self.root.name)

    # ---- lifecycle -------------------------------------------------------

    @classmethod
    def create(cls, root: Path, config: ProjectConfig | None = None) -> "Workspace":
        ws = cls(root, config)
        ws.ensure_dirs()
        ws.save()
        return ws

    @classmethod
    def open(cls, root: Path) -> "Workspace":
        root = Path(root).resolve()
        cfg_path = root / cls.CONFIG_NAME
        if not cfg_path.is_file():
            raise FileNotFoundError(f"no {cls.CONFIG_NAME} in {root}")
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return cls(root, ProjectConfig.from_dict(data))

    @classmethod
    def is_workspace(cls, root: Path) -> bool:
        return (Path(root) / cls.CONFIG_NAME).is_file()

    def ensure_dirs(self) -> None:
        for rel in SUBDIRS:
            (self.root / rel).mkdir(parents=True, exist_ok=True)

    def save(self) -> None:
        self.config.modified = time.time()
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / self.CONFIG_NAME
        path.write_text(json.dumps(self.config.to_dict(), indent=2), encoding="utf-8")

    # ---- paths -----------------------------------------------------------

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    @property
    def source(self) -> Path:
        return self.root / "source"

    @property
    def extracted(self) -> Path:
        return self.root / "extracted"

    @property
    def normalized(self) -> Path:
        return self.root / "normalized"

    @property
    def converted(self) -> Path:
        return self.root / "converted"

    @property
    def bo2(self) -> Path:
        return self.root / "bo2"

    @property
    def zone_source(self) -> Path:
        return self.bo2 / "zone_source"

    @property
    def zone_raw(self) -> Path:
        """OAT resolves `zone_raw/<project>` relative to the base folder."""
        return self.bo2 / "zone_raw" / self.config.effective_zone_name()

    @property
    def zone_out(self) -> Path:
        return self.bo2 / "zone_out" / self.config.effective_zone_name()

    @property
    def logs(self) -> Path:
        return self.root / "logs"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def fastfile(self) -> Path:
        name = self.config.effective_zone_name()
        return self.zone_out / f"{name}.ff"

    # ---- artefacts -------------------------------------------------------

    def write_report(self, name: str, payload: dict[str, Any]) -> Path:
        self.reports.mkdir(parents=True, exist_ok=True)
        path = self.reports / name
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return path

    def read_report(self, name: str) -> dict[str, Any] | None:
        path = self.reports / name
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def write_text(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def reset_stage(self, stage: str) -> None:
        """
        Wipe one stage's output so it can be re-run cleanly.

        `source/` is deliberately not resettable here -- nothing in the
        pipeline is allowed to delete the user's input.
        """
        if stage == "source":
            raise ValueError("source/ is read-only")
        target = self.root / stage
        if target.is_dir():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)

    def size_on_disk(self) -> int:
        return sum(f.stat().st_size for f in self.root.rglob("*") if f.is_file())

    def summary(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "name": self.config.name,
            "source_game": self.config.source_game,
            "source_map": self.config.source_map,
            "profile": self.config.profile,
            "fastfile": str(self.fastfile) if self.fastfile.is_file() else None,
            "fastfile_bytes": self.fastfile.stat().st_size if self.fastfile.is_file() else 0,
            "size_on_disk": self.size_on_disk(),
        }


def default_project_root(map_name: str) -> Path:
    """
    Where a new project goes when the user did not say.

    Deliberately NOT the current directory. The frozen executable is normally
    launched from the folder it was unpacked into, so defaulting to the working
    directory writes gigabytes of extracted assets in among the application's
    own files -- and a rebuild then fails because the conversion has the DLLs
    open. That happened.

    Documents is writable, stable, outside the install, and somewhere a user
    can actually find their ports later.
    """
    import os

    name = "".join(c if c.isalnum() or c in "-_" else "_" for c in (map_name or "port"))

    documents = Path(os.path.expandvars(r"%USERPROFILE%\Documents"))
    base = documents / "codport" if documents.is_dir() else Path.cwd()
    return base / f"{name}_bo2"
