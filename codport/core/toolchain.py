"""
Toolchain discovery.

This program ships no Call of Duty assets and no Call of Duty binaries. It
drives third-party tools that the user already has, against game files the user
already owns. This module finds them, verifies they run, and reports honestly
about what is missing -- because a missing tool changes what the pipeline is
capable of, and the UI needs to say so up front rather than fail at build time.

Tools we drive:

  OpenAssetTools (Laupetin)   Unlinker.exe / Linker.exe / ImageConverter.exe
                              The only public toolchain that reads IW3/IW4/IW5/
                              T5/T6 fastfiles and *writes* T6 ones. T6 never
                              received official mod tools.
  gsc-tool (xensik)           Compiles T6 GSC to ScriptParseTree bytecode.
                              Required, not optional: Black Ops II reads
                              scripts out of a fastfile as bytecode, so without
                              it no script the port produces can run.
  texconv (Microsoft)         Optional; better BCn encoding than Pillow.
"""

from __future__ import annotations

import json
import os
import sys
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from codport.core.errors import ToolchainError
from codport.core.process import ProcessRunner

# ---------------------------------------------------------------------------
# where to look
# ---------------------------------------------------------------------------

#: Directories that commonly hold an OpenAssetTools release on Windows.
OAT_HINTS: tuple[str, ...] = (
    r"%USERPROFILE%\Downloads\oat-windows",
    r"%USERPROFILE%\Downloads\OpenAssetTools",
    r"%USERPROFILE%\Desktop\oat-windows",
    r"%USERPROFILE%\Desktop\OpenAssetTools",
    r"%LOCALAPPDATA%\OpenAssetTools",
    r"C:\OpenAssetTools",
    r"C:\oat",
)

GSC_TOOL_HINTS: tuple[str, ...] = (
    r"%USERPROFILE%\Downloads\gsc-tool.exe",
    r"%USERPROFILE%\Desktop\gsc-tool.exe",
)

#: Activision/Steam install roots, keyed by the engine tag OAT uses.
GAME_HINTS: dict[str, tuple[str, ...]] = {
    "iw3": (
        r"{drive}\Program Files (x86)\Activision\Call of Duty 4",
        r"{drive}\Program Files (x86)\Steam\steamapps\common\Call of Duty 4",
    ),
    "t4": (
        r"{drive}\Program Files (x86)\Activision\Call of Duty - World at War",
        # Retail disc and Steam's Activision folder name it without the dash.
        r"{drive}\Program Files (x86)\Activision\Call of Duty World At War",
        r"{drive}\Program Files (x86)\Steam\steamapps\common\Call of Duty World at War",
    ),
    "iw4": (
        r"{drive}\Program Files (x86)\Activision\Call of Duty - Modern Warfare 2",
        r"{drive}\Program Files (x86)\Steam\steamapps\common\Call of Duty Modern Warfare 2",
    ),
    "t5": (
        r"{drive}\Program Files (x86)\Activision\Call of Duty - Black Ops",
        r"{drive}\Program Files (x86)\Steam\steamapps\common\Call of Duty Black Ops",
    ),
    "iw5": (
        r"{drive}\Program Files (x86)\Activision\Call of Duty - Modern Warfare 3",
        r"{drive}\Program Files (x86)\Steam\steamapps\common\Call of Duty Modern Warfare 3",
    ),
    "t6": (
        r"{drive}\Program Files (x86)\Activision\Call of Duty - Black Ops 2",
        r"{drive}\Program Files (x86)\Steam\steamapps\common\Call of Duty Black Ops II",
    ),
    "t7": (
        r"{drive}\Program Files (x86)\Steam\steamapps\common\Call of Duty Black Ops III",
    ),
}

SEARCH_DRIVES: tuple[str, ...] = ("C:", "D:", "E:", "F:", "G:", "H:", "W:")


def _expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path)))


def _bundle_roots() -> list[Path]:
    """
    Directories that `tools/` may sit under, best first.

    Running from source that is just the project root. A PyInstaller folder
    build is less obvious: modules live under `_internal/`, so walking up from
    `__file__` lands inside the bundle rather than beside the executable, and
    PyInstaller 6 puts bundled data under `_internal/` while earlier versions
    put it next to the exe. Both are checked, so the vendored tools are found
    either way instead of silently falling back to whatever copy happens to be
    elsewhere on the machine.
    """
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        roots = [exe_dir, exe_dir / "_internal"]
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        return [r for r in dict.fromkeys(roots)]
    return [Path(__file__).resolve().parents[2]]


#: Tools a separate edition always takes from its own bundle (see separate_edition).
EDITION_BUNDLED_TOOLS = ("world_linker", "world_unlinker", "t4_unlinker")


def separate_edition() -> str | None:
    """
    The edition named by `codport_edition.txt` beside a frozen exe (the World at War build in
    dist_waw), or None for the main tool. A separate edition uses only its own bundled world tools and
    never saves their paths to the shared settings, so it cannot change what the main tool runs.
    """
    if not getattr(sys, "frozen", False):
        return None
    marker = Path(sys.executable).resolve().parent / "codport_edition.txt"
    try:
        return marker.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _bundle_root() -> Path:
    """The primary bundle root. Prefer `_vendored` when looking for a tool."""
    return _bundle_roots()[0]


def _vendored(*parts: str) -> list[Path]:
    """Candidate paths for a vendored tool, across every bundle layout."""
    return [root.joinpath(*parts) for root in _bundle_roots()]


# ---------------------------------------------------------------------------
# tool records
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Tool:
    """One external executable, and whether we could actually use it."""

    key: str
    label: str
    path: Path | None = None
    version: str = ""
    required_for: tuple[str, ...] = ()
    note: str = ""

    @property
    def available(self) -> bool:
        return self.path is not None and self.path.is_file()

    def require(self) -> Path:
        if not self.available:
            raise ToolchainError(
                f"{self.label} is not configured. It is required for: "
                + ", ".join(self.required_for or ("this operation",))
                + f". {self.note}".rstrip()
            )
        assert self.path is not None
        return self.path

    def to_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "path": str(self.path) if self.path else None,
            "version": self.version,
            "available": self.available,
            "required_for": list(self.required_for),
            "note": self.note,
        }


@dataclass(slots=True)
class GameInstall:
    """A located Call of Duty installation the user owns."""

    engine: str
    label: str
    root: Path
    zone_dirs: list[Path] = field(default_factory=list)

    def fastfiles(self) -> list[Path]:
        out: list[Path] = []
        for d in self.zone_dirs:
            out.extend(sorted(d.rglob("*.ff")))
        return out

    def to_dict(self) -> dict[str, object]:
        return {
            "engine": self.engine,
            "label": self.label,
            "root": str(self.root),
            "zone_dirs": [str(d) for d in self.zone_dirs],
        }


ENGINE_LABELS: dict[str, str] = {
    "iw3": "Call of Duty 4: Modern Warfare",
    "t4": "Call of Duty: World at War",
    "iw4": "Call of Duty: Modern Warfare 2",
    "t5": "Call of Duty: Black Ops",
    "iw5": "Call of Duty: Modern Warfare 3",
    "t6": "Call of Duty: Black Ops II",
    "t7": "Call of Duty: Black Ops III",
    "s1": "Call of Duty: Advanced Warfare",
    "iw6": "Call of Duty: Ghosts",
    "iw7": "Call of Duty: Infinite Warfare",
    "s2": "Call of Duty: WWII",
    "iw8": "Call of Duty: Modern Warfare (2019)",
}


# ---------------------------------------------------------------------------
# the toolchain
# ---------------------------------------------------------------------------


@dataclass
class Toolchain:
    """
    Everything external the pipeline can reach.

    Construct with `Toolchain.discover()` for autodetection, then override
    anything from settings. `capabilities()` is what the UI shows.
    """

    unlinker: Tool = field(default_factory=lambda: Tool(
        "unlinker", "OpenAssetTools Unlinker",
        required_for=("reading source fastfiles", "BO2 database introspection"),
        note="Get it from github.com/Laupetin/OpenAssetTools (releases).",
    ))
    linker: Tool = field(default_factory=lambda: Tool(
        "linker", "OpenAssetTools Linker",
        required_for=("building the BO2 fastfile",),
        note="Ships in the same OpenAssetTools release as Unlinker.",
    ))
    image_converter: Tool = field(default_factory=lambda: Tool(
        "image_converter", "OpenAssetTools ImageConverter",
        required_for=("DDS to IWI texture conversion",),
        note="Ships in the same OpenAssetTools release as Unlinker.",
    ))
    gsc_tool: Tool = field(default_factory=lambda: Tool(
        "gsc_tool", "gsc-tool (xensik)",
        required_for=("compiling translated GSC to Black Ops II bytecode",),
        note="Vendored in tools/gsc-tool. Black Ops II stores scripts in a "
             "fastfile as compiled bytecode, not source, so without this no "
             "translated script can run -- the map loads and then aborts with "
             "'Unresolved external: main'.",
    ))
    texconv: Tool = field(default_factory=lambda: Tool(
        "texconv", "DirectXTex texconv",
        required_for=("high quality BCn compression",),
        note="Optional. Pillow is used when absent.",
    ))
    world_linker: Tool = field(default_factory=lambda: Tool(
        "world_linker", "OpenAssetTools Linker (world-capable build)",
        required_for=("native Black Ops II world compilation",),
        note="Build from github.com/LJW-Dev/OpenAssetTools branch "
             "bsp-compilation (PR #539). GPL-3.0; driven as a separate "
             "executable. Without it only the collision-primitive fallback "
             "is available.",
    ))
    world_unlinker: Tool = field(default_factory=lambda: Tool(
        "world_unlinker", "OpenAssetTools Unlinker (world-capable build)",
        required_for=("extracting the source map's own world",),
        note="Vendored in tools/oat-world. Carries codport's T5/T6 GfxWorld, "
             "clipMap_t and ComWorld dumpers, which no public OpenAssetTools "
             "release has. Without it a port has no source geometry, collision "
             "or baked lighting to work from and falls back to reconstructing "
             "floors from AI path nodes.",
    ))

    t4_unlinker: Tool = field(default_factory=lambda: Tool(
        "t4_unlinker", "OpenAssetTools Unlinker (World at War build)",
        required_for=("reading World at War fastfiles",),
        note="Vendored in tools/oat-t4. Upstream OpenAssetTools (which reads T4 zones) with the B2W "
             "World at War dumpers and codport's world package dumpers ported to T4, so a WaW map is "
             "extracted into the same world package a Black Ops map is.",
    ))

    ffmpeg: Tool = field(default_factory=lambda: Tool(
        "ffmpeg", "FFmpeg",
        required_for=("decoding the source game's own audio",),
        note="Optional. Without it the map's sound aliases are substituted "
             "with Black Ops II audio instead of rebuilt from the original. "
             "Put ffmpeg.exe in tools/ffmpeg or on PATH.",
    ))

    games: dict[str, GameInstall] = field(default_factory=dict)
    plutonium_storage: Path | None = None
    runner: ProcessRunner = field(default_factory=ProcessRunner)

    # ---- discovery -------------------------------------------------------

    @classmethod
    def discover(cls, extra_search: Iterable[str | Path] = ()) -> "Toolchain":
        tc = cls()
        tc.find_oat(extra_search)
        tc.find_gsc_tool(extra_search)
        tc.find_world_linker(extra_search)
        tc.find_world_unlinker(extra_search)
        tc.find_t4_unlinker(extra_search)
        tc.find_texconv()
        tc.find_ffmpeg()
        tc.find_games()
        tc.find_plutonium()
        return tc

    def find_oat(self, extra_search: Iterable[str | Path] = ()) -> bool:
        """
        Locate an OpenAssetTools release directory.

        All three binaries must come from the SAME directory. Mixing versions
        produces zone files the other half of the toolchain cannot read.
        """
        candidates: list[Path] = [Path(p) for p in extra_search]
        candidates += [_expand(h) for h in OAT_HINTS]

        # A sibling copy inside this project wins, so a portable install works.
        candidates[:0] = _vendored("tools", "oat")

        on_path = shutil.which("Unlinker.exe") or shutil.which("Unlinker")
        if on_path:
            candidates.insert(0, Path(on_path).parent)

        for d in candidates:
            if not d.is_dir():
                continue
            unl, lnk, img = (
                d / "Unlinker.exe",
                d / "Linker.exe",
                d / "ImageConverter.exe",
            )
            if unl.is_file() and lnk.is_file():
                self.unlinker.path = unl
                self.linker.path = lnk
                self.image_converter.path = img if img.is_file() else None
                self.unlinker.version = self._probe_version(unl)
                self.linker.version = self.unlinker.version
                self.image_converter.version = self.unlinker.version
                return True
        return False

    def find_gsc_tool(self, extra_search: Iterable[str | Path] = ()) -> bool:
        candidates: list[Path] = []
        for p in extra_search:
            p = Path(p)
            candidates += [p] if p.is_file() else [p / "gsc-tool.exe"]
        candidates += [_expand(h) for h in GSC_TOOL_HINTS]

        # The vendored copy wins. Scripts cannot ship without a compiler, so
        # the build must not depend on an unrelated folder still being there.
        candidates[:0] = (
            _vendored("tools", "gsc-tool", "gsc-tool.exe")
            + _vendored("tools", "gsc-tool.exe")
        )

        # Reuse the copy from the user's other BO2 projects if present.
        projects = _expand(r"%USERPROFILE%\Desktop\My Projects")
        if projects.is_dir():
            candidates += sorted(projects.glob("*/tools/gsc-tool.exe"))

        found = shutil.which("gsc-tool")
        if found:
            candidates.append(Path(found))

        for p in candidates:
            if p.is_file():
                self.gsc_tool.path = p
                return True
        return False

    def find_world_linker(self, extra_search: Iterable[str | Path] = ()) -> bool:
        """
        Locate a Linker.exe that can compile T6 world assets.

        Deliberately separate from `linker`: the stock OpenAssetTools release
        cannot build a GfxWorld, so using it for native world compilation would
        fail confusingly. This must be the PR #539 build.
        """
        candidates: list[Path] = []
        for p in extra_search:
            p = Path(p)
            candidates += [p] if p.is_file() else [p / "Linker.exe"]

        candidates += _vendored("tools", "oat-world", "Linker.exe")
        candidates += [
            _expand(r"%USERPROFILE%\Downloads\oat-world\Linker.exe"),
            _expand(r"%USERPROFILE%\Desktop\oat-world\Linker.exe"),
        ]

        for path in candidates:
            if path.is_file() and self._linker_supports_world(path):
                self.world_linker.path = path
                self.world_linker.version = self._probe_version(path)
                return True
        return False

    def find_world_unlinker(self, extra_search: Iterable[str | Path] = ()) -> bool:
        """
        Locate an Unlinker.exe that can dump a source map's world.

        Kept separate from `unlinker` for the same reason `world_linker` is kept
        separate from `linker`: no public OpenAssetTools release contains a
        GfxWorld or clipMap_t dumper, so a stock build silently extracts a map
        with no world in it. The signal is the package directory name the dumpers
        write, which only this build contains.
        """
        candidates: list[Path] = []
        for p in extra_search:
            p = Path(p)
            candidates += [p] if p.is_file() else [p / "Unlinker.exe"]

        candidates += _vendored("tools", "oat-world", "Unlinker.exe")
        candidates += [
            _expand(r"%USERPROFILE%\Downloads\oat-world\Unlinker.exe"),
            _expand(r"%USERPROFILE%\Desktop\oat-world\Unlinker.exe"),
        ]

        for path in candidates:
            if path.is_file() and self._unlinker_dumps_world(path):
                self.world_unlinker.path = path
                self.world_unlinker.version = self._probe_version(path)
                return True
        return False

    def _unlinker_dumps_world(self, path: Path) -> bool:
        """
        Confirm this Unlinker really has the world dumpers.

        Same approach as `_linker_supports_world`: ask the binary rather than the
        version string, because the version is unchanged by adding a dumper.
        """
        try:
            blob = path.read_bytes()
        except OSError:
            return False
        return b"codportWorldPackage" in blob and b"worldpkg/" in blob

    def find_t4_unlinker(self, extra_search: Iterable[str | Path] = ()) -> bool:
        """Locate the World at War Unlinker (tools/oat-t4): only it reads T4 zones into a world package."""
        candidates: list[Path] = []
        for p in extra_search:
            p = Path(p)
            candidates += [p / "oat-t4" / "Unlinker.exe"] if p.is_dir() else []
        candidates += _vendored("tools", "oat-t4", "Unlinker.exe")
        for path in candidates:
            if path.is_file():
                self.t4_unlinker.path = path
                self.t4_unlinker.version = self._probe_version(path)
                return True
        return False

    def source_unlinker(self) -> Tool:
        """
        The Unlinker to read source fastfiles with.

        Prefers the world-capable build so that extraction recovers the map's own
        geometry, collision and lighting. The stock build still works for every
        other asset type, so this degrades rather than failing.
        """
        return self.world_unlinker if self.world_unlinker.available else self.unlinker

    def _linker_supports_world(self, path: Path) -> bool:
        """
        Confirm this Linker really can build worlds.

        A stock build accepts the `>map` directive's presence but has no BSP
        creator behind it, so the only reliable signal is whether the binary
        contains the world compiler's own diagnostics.
        """
        try:
            blob = path.read_bytes()
        except OSError:
            return False
        return b"BSP Creator" in blob or b"map_gfx.gltf" in blob

    def find_texconv(self) -> bool:
        found = shutil.which("texconv") or shutil.which("texconv.exe")
        if found:
            self.texconv.path = Path(found)
            return True
        return False

    def find_ffmpeg(self) -> bool:
        candidates: list[Path] = (
            _vendored("tools", "ffmpeg", "ffmpeg.exe")
            + _vendored("tools", "ffmpeg", "bin", "ffmpeg.exe")
        )
        found = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
        if found:
            candidates.append(Path(found))
        candidates += [_expand(h) for h in (
            r"C:\ffmpeg\bin\ffmpeg.exe",
            r"%ProgramFiles%\ffmpeg\bin\ffmpeg.exe",
            r"%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe",
        )]
        for path in candidates:
            if path.is_file():
                self.ffmpeg.path = path
                return True
        return False

    def find_games(self) -> dict[str, GameInstall]:
        """Scan likely install roots on every fixed drive."""
        for engine, templates in GAME_HINTS.items():
            if engine in self.games:
                continue
            for template in templates:
                for drive in SEARCH_DRIVES:
                    root = Path(template.format(drive=drive))
                    if not root.is_dir():
                        continue
                    zones = [d for d in (root / "zone", root / "main") if d.is_dir()]
                    if not zones:
                        continue
                    self.games[engine] = GameInstall(
                        engine=engine,
                        label=ENGINE_LABELS.get(engine, engine.upper()),
                        root=root,
                        zone_dirs=zones,
                    )
                    break
                if engine in self.games:
                    break
        return self.games

    def find_plutonium(self) -> Path | None:
        p = _expand(r"%LOCALAPPDATA%\Plutonium\storage\t6")
        if p.is_dir():
            self.plutonium_storage = p
        return self.plutonium_storage

    def _probe_version(self, exe: Path) -> str:
        res = self.runner.run([exe, "--version"], timeout=30, label="version")
        text = res.output.strip().splitlines()
        return text[0].strip() if text else ""

    # ---- reporting -------------------------------------------------------

    @property
    def tools(self) -> list[Tool]:
        return [
            self.unlinker,
            self.linker,
            self.image_converter,
            self.gsc_tool,
            self.world_linker,
            self.world_unlinker,
            self.t4_unlinker,
            self.texconv,
            self.ffmpeg,
        ]

    def capabilities(self) -> dict[str, bool]:
        """
        What the pipeline can actually do right now.

        The UI greys out stages whose capability is False instead of letting
        the user start a conversion that cannot finish.
        """
        return {
            "read_source_fastfiles": self.unlinker.available,
            "build_bo2_fastfile": self.linker.available,
            "convert_textures": self.image_converter.available,
            "introspect_bo2_database": self.unlinker.available and "t6" in self.games,
            "validate_gsc": self.gsc_tool.available,
            "compile_native_world": self.world_linker.available,
            "extract_source_world": self.world_unlinker.available,
            "install_to_plutonium": self.plutonium_storage is not None,
            "decode_source_audio": self.ffmpeg.available,
            "resolve_bo2_techsets": "t6" in self.games,
        }

    def missing_requirements(self) -> list[str]:
        optional = {"texconv", "world_linker", "world_unlinker", "ffmpeg"}
        return [t.label for t in self.tools if not t.available and t.key not in optional]

    #: Black Ops II fastfiles to load before linking, so referenced assets can
    #: be resolved. Loading several matters: engine-generated images such as
    #: `$identitynormalmap` are only reachable once `code_post_gfx_mp` is
    #: loaded alongside `common_mp`, and a reference the linker cannot resolve
    #: fails the build.
    LOAD_ZONES: tuple[str, ...] = (
        "zone/all/common_mp.ff",
        "zone/all/common_zm.ff",
        "zone/all/code_post_gfx_mp.ff",
        "zone/all/code_post_gfx_zm.ff",
        "zone/all/common.ff",
    )

    def bo2_load_zones(self, gamemode: str | None = None) -> list[Path]:
        """
        Every BO2 fastfile worth loading at link time, in order.

        With a `gamemode`, the zones the game really has loaded when a map of that
        mode runs. Linking against those makes a reference that would dangle at
        runtime fail at link time instead: `common_zm` resolves plenty for a
        multiplayer link and is never loaded for a multiplayer map. Without one,
        the wider historical set used to learn the database.
        """
        game = self.games.get("t6")
        if not game:
            return []
        if gamemode:
            from codport.bo2.runtime_zones import runtime_zone_paths

            return runtime_zone_paths(game.root, gamemode, self.plutonium_storage)
        return [p for rel in self.LOAD_ZONES if (p := game.root / rel).is_file()]

    def bo2_common_ff(self) -> Path | None:
        """The primary fastfile to link against, or None."""
        zones = self.bo2_load_zones()
        return zones[0] if zones else None

    def to_dict(self) -> dict[str, object]:
        return {
            "tools": [t.to_dict() for t in self.tools],
            "games": {k: v.to_dict() for k, v in self.games.items()},
            "plutonium_storage": str(self.plutonium_storage) if self.plutonium_storage else None,
            "capabilities": self.capabilities(),
        }

    # ---- persistence -----------------------------------------------------

    def save(self, path: Path) -> None:
        payload = {
            "unlinker": str(self.unlinker.path) if self.unlinker.path else None,
            "linker": str(self.linker.path) if self.linker.path else None,
            "image_converter": str(self.image_converter.path) if self.image_converter.path else None,
            "gsc_tool": str(self.gsc_tool.path) if self.gsc_tool.path else None,
            "world_linker": str(self.world_linker.path) if self.world_linker.path else None,
            "world_unlinker": str(self.world_unlinker.path) if self.world_unlinker.path else None,
            "t4_unlinker": str(self.t4_unlinker.path) if self.t4_unlinker.path else None,
            "texconv": str(self.texconv.path) if self.texconv.path else None,
            "ffmpeg": str(self.ffmpeg.path) if self.ffmpeg.path else None,
            "games": {k: str(v.root) for k, v in self.games.items()},
        }
        if separate_edition():
            # A separate edition's own bundled tools never become the main tool's saved choice.
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
            for key in EDITION_BUNDLED_TOOLS:
                payload[key] = saved.get(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Toolchain":
        tc = cls()
        if not path.is_file():
            return cls.discover()
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("unlinker", "linker", "image_converter", "gsc_tool",
                    "world_linker", "world_unlinker", "t4_unlinker", "texconv", "ffmpeg"):
            raw = data.get(key)
            if raw and Path(raw).is_file():
                getattr(tc, key).path = Path(raw)
        if separate_edition():
            # A separate edition (codport_edition.txt beside the exe) runs its own bundled Linker and
            # Unlinkers, whatever the shared settings file names.
            for key in EDITION_BUNDLED_TOOLS:
                getattr(tc, key).path = None
        # Tools added after the settings file was written are absent from it.
        # Discover anything still missing rather than reporting a capability as
        # unavailable purely because the cache is older than the feature.
        if not tc.unlinker.available or not tc.linker.available:
            tc.find_oat()
        if not tc.gsc_tool.available:
            tc.find_gsc_tool()
        if not tc.world_linker.available:
            tc.find_world_linker()
        if not tc.world_unlinker.available:
            tc.find_world_unlinker()
        if not tc.t4_unlinker.available:
            tc.find_t4_unlinker()
        if not tc.texconv.available:
            tc.find_texconv()
        if not tc.ffmpeg.available:
            tc.find_ffmpeg()

        for engine, root in (data.get("games") or {}).items():
            r = Path(root)
            if r.is_dir():
                tc.games[engine] = GameInstall(
                    engine=engine,
                    label=ENGINE_LABELS.get(engine, engine.upper()),
                    root=r,
                    zone_dirs=[d for d in (r / "zone", r / "main") if d.is_dir()],
                )
        # A game installed after the settings were saved (World at War for its first port) is looked for too;
        # find_games leaves every saved install as it is.
        tc.find_games()
        tc.find_plutonium()
        return tc


def settings_path() -> Path:
    """Where the persisted toolchain configuration lives."""
    base = _expand(r"%LOCALAPPDATA%\codport")
    return base / "toolchain.json"
