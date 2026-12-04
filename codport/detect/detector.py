"""
Source format detection.

The user points at a file or a folder and the tool works out what it is.
Nobody should have to tell a porting tool which game a map came from when the
answer is written in the first twelve bytes.

Detection combines several independent signals and reports every one of them as
evidence, because the user is allowed to override the conclusion and cannot
judge an override without seeing the reasoning:

  1. fastfile header magic + version      (decisive when present)
  2. directory layout                     (zone/ + main/*.iwd is pre-T6)
  3. map naming convention                (mp_ / zm_ / sp_ / zombie_)
  4. sibling asset types                  (.iwi versions, .ipak, .xpak)
  5. an already-extracted asset dump      (Greyhound/Wraith output)

The result is a ranked list. The UI shows the winner with its confidence and
lets the user pick a runner-up.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from codport.core.toolchain import ENGINE_LABELS
from codport.detect.signatures import (
    EXPORT_ONLY,
    OAT_SUPPORTED,
    Signature,
    engine_is_supported,
    identify_fastfile,
)
from codport.formats.iwi import read_iwi_header

#: Map-name prefixes and what game mode they imply. Checked longest first.
MAP_TYPE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("nazi_zombie_", "zombies"),  # World at War's zombies maps (nazi_zombie_prototype, custom maps)
    ("zombie_", "zombies"),
    ("zm_", "zombies"),
    ("zombietron", "zombies"),
    ("mp_", "multiplayer"),
    ("so_", "campaign"),
    ("sp_", "campaign"),
    ("cp_", "campaign"),
)

#: Black Ops II's campaign levels, by base name (la_1b, pakistan_3 ... fold onto these).
BO2_CAMPAIGN_LEVELS: frozenset[str] = frozenset({
    "angola", "monsoon", "afghanistan", "nicaragua", "pakistan", "karma", "panama", "yemen", "blackout",
    "la", "la_1", "la_2", "haiti",
})

#: Files that are never the map itself.
_NOISE = re.compile(
    r"(_patch|_load|_lighting|_tl|patch_|^en_|^fr_|^de_|^localized|^common|^code_post|"
    r"^ui_|^frontend|^techsets|^mod$)",
    re.IGNORECASE,
)


@dataclass
class EngineCandidate:
    engine: str
    label: str
    confidence: float
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "engine": self.engine,
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "percent": f"{self.confidence * 100:.0f}%",
            "evidence": self.evidence,
        }


@dataclass
class DetectionResult:
    """What the detector concluded, and everything it based that on."""

    path: str = ""
    candidates: list[EngineCandidate] = field(default_factory=list)
    fastfiles: list[Path] = field(default_factory=list)
    map_name: str = ""
    map_type: str = "unknown"
    platform: str = "pc"
    input_kind: str = "unknown"
    """fastfile | zone_folder | game_install | asset_dump | unknown"""
    evidence: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def engine(self) -> str:
        return self.candidates[0].engine if self.candidates else ""

    @property
    def label(self) -> str:
        return self.candidates[0].label if self.candidates else "Unknown"

    @property
    def confidence(self) -> float:
        return self.candidates[0].confidence if self.candidates else 0.0

    @property
    def supported(self) -> bool:
        return self.engine in OAT_SUPPORTED

    def supported_reason(self) -> str:
        if not self.engine:
            return "no engine identified"
        return engine_is_supported(self.engine)[1]

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "detected_game": self.label,
            "engine": self.engine,
            "confidence": round(self.confidence, 4),
            "confidence_percent": f"{self.confidence * 100:.0f}%",
            "detected_map": self.map_name,
            "detected_type": self.map_type,
            "platform": self.platform,
            "input_kind": self.input_kind,
            "supported": self.supported,
            "supported_reason": self.supported_reason(),
            "fastfiles": [str(f) for f in self.fastfiles],
            "candidates": [c.to_dict() for c in self.candidates],
            "evidence": self.evidence,
            "warnings": self.warnings,
        }

    def render(self) -> str:
        lines = [
            f"Detected Game:  {self.label}",
            f"Confidence:     {self.confidence * 100:.0f}%",
            f"Detected Map:   {self.map_name or '(unknown)'}",
            f"Detected Type:  {self.map_type.title()}",
            f"Input:          {self.input_kind}",
            f"Supported:      {'yes' if self.supported else 'no'} - {self.supported_reason()}",
        ]
        if self.evidence:
            lines.append("\nEvidence:")
            lines += [f"  - {e}" for e in self.evidence]
        if self.warnings:
            lines.append("\nWarnings:")
            lines += [f"  ! {w}" for w in self.warnings]
        return "\n".join(lines)


class Detector:
    """Non-destructive. Opens files read-only and never writes anything."""

    #: How many .ff files to header-check in a big folder before stopping.
    MAX_PROBE = 64

    def detect(self, path: str | Path) -> DetectionResult:
        p = Path(path)
        result = DetectionResult(path=str(p))

        if not p.exists():
            result.warnings.append(f"path does not exist: {p}")
            return result

        if p.is_file():
            self._detect_file(p, result)
        else:
            self._detect_folder(p, result)

        self._rank(result)
        self._infer_map(result)
        return result

    # ---- inputs ----------------------------------------------------------

    def _detect_file(self, p: Path, result: DetectionResult) -> None:
        if p.suffix.lower() != ".ff":
            result.warnings.append(
                f"{p.name} is not a .ff file; point at a fastfile, a zone folder, "
                "or an extracted asset dump"
            )
            result.input_kind = "unknown"
            return

        result.input_kind = "fastfile"
        result.fastfiles = [p]
        sig, evidence = identify_fastfile(p)
        result.evidence.append(evidence)
        if sig:
            self._add(result, sig.engine, sig.label, sig.confidence, evidence)

    def _detect_folder(self, p: Path, result: DetectionResult) -> None:
        from codport.detect.source_files import source_fastfiles

        fastfiles = source_fastfiles(p)

        if fastfiles:
            result.input_kind = "game_install" if (p / "main").is_dir() else "zone_folder"
            result.fastfiles = fastfiles
            self._probe_fastfiles(fastfiles, result)
        else:
            self._detect_asset_dump(p, result)

        self._layout_signals(p, result)

    def _probe_fastfiles(self, fastfiles: list[Path], result: DetectionResult) -> None:
        """Header-check a sample and let the majority win."""
        # Prefer map-looking files: they identify the engine and the map at once.
        ordered = sorted(fastfiles, key=lambda f: (bool(_NOISE.search(f.stem)), f.stem))
        sample = ordered[: self.MAX_PROBE]

        votes: Counter[str] = Counter()
        labels: dict[str, str] = {}
        best_conf: dict[str, float] = {}

        for ff in sample:
            sig, evidence = identify_fastfile(ff)
            if sig:
                votes[sig.engine] += 1
                labels[sig.engine] = sig.label
                best_conf[sig.engine] = max(best_conf.get(sig.engine, 0.0), sig.confidence)
            elif len(result.evidence) < 6:
                result.evidence.append(evidence)

        if not votes:
            result.warnings.append(
                f"none of the {len(sample)} fastfiles examined had a recognised header"
            )
            return

        total = sum(votes.values())
        for engine, count in votes.most_common():
            share = count / total
            # A unanimous folder is strong evidence; a mixed one is not.
            conf = best_conf[engine] * (0.6 + 0.4 * share)
            self._add(
                result,
                engine,
                labels[engine],
                conf,
                f"{count} of {total} fastfiles examined have {labels[engine]} headers",
            )

    def _detect_asset_dump(self, p: Path, result: DetectionResult) -> None:
        """
        Recognise an already-extracted asset folder.

        This is the only route in for engines with no public fastfile reader,
        and it is a legitimate one: Greyhound and Wraith produce exactly this
        layout, and the pipeline can convert from it.
        """
        markers = {
            "xmodel": (p / "xmodel").is_dir() or (p / "xmodels").is_dir(),
            "model_export": (p / "model_export").is_dir(),
            "materials": (p / "materials").is_dir(),
            "images": (p / "images").is_dir() or (p / "_images").is_dir(),
            "maps": (p / "maps").is_dir(),
            "zone_source": (p / "zone_source").is_dir(),
            "sound": (p / "sound").is_dir() or (p / "sounds").is_dir(),
        }
        hits = [k for k, v in markers.items() if v]

        if len(hits) >= 2:
            result.input_kind = "asset_dump"
            result.evidence.append(
                "extracted asset dump: found " + ", ".join(sorted(hits)) + "/"
            )
            self._engine_from_dump(p, result)
        else:
            result.warnings.append(
                "no fastfiles and no recognisable asset-dump layout found here"
            )

    def _engine_from_dump(self, p: Path, result: DetectionResult) -> None:
        """An OAT dump records its engine in every JSON it writes."""
        import json

        for sub in ("xmodel", "materials"):
            folder = p / sub
            if not folder.is_dir():
                continue
            for js in list(folder.rglob("*.json"))[:5]:
                try:
                    data = json.loads(js.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                engine = data.get("_game")
                if engine:
                    self._add(
                        result,
                        engine,
                        ENGINE_LABELS.get(engine, engine.upper()),
                        0.97,
                        f'{js.name} declares "_game": "{engine}"',
                    )
                    return

        # Fall back to the IWI container version, which is engine-specific.
        images = p / "images"
        if images.is_dir():
            for iwi in list(images.glob("*.iwi"))[:5]:
                info = read_iwi_header(iwi)
                if info.valid and info.engine in ENGINE_LABELS:
                    self._add(
                        result,
                        info.engine,
                        ENGINE_LABELS[info.engine],
                        0.80,
                        f"{iwi.name} is an IWI version {info.version} ({info.engine})",
                    )
                    return

    def _layout_signals(self, p: Path, result: DetectionResult) -> None:
        """Weak corroborating signals from the directory structure."""
        if (p / "main").is_dir() and list((p / "main").glob("*.iwd")):
            result.evidence.append("main/*.iwd present: pre-Black Ops II asset packaging")
        if list(p.glob("*.ipak")) or list((p / "zone").glob("**/*.ipak")):
            result.evidence.append("*.ipak present: Black Ops II era streamed images")
        if list(p.rglob("*.xpak")):
            result.evidence.append("*.xpak present: Black Ops III or later")
            self._add(result, "t7", ENGINE_LABELS["t7"], 0.55, "*.xpak packaging")
        if (p / "players").is_dir() or (p / "player").is_dir():
            result.evidence.append("player profile folder present: this is a game install root")

    # ---- conclusion ------------------------------------------------------

    def _add(
        self, result: DetectionResult, engine: str, label: str, confidence: float, evidence: str
    ) -> None:
        for c in result.candidates:
            if c.engine == engine:
                # Corroboration raises confidence but never to certainty.
                c.confidence = min(0.99, max(c.confidence, confidence) + 0.02)
                if evidence not in c.evidence:
                    c.evidence.append(evidence)
                return
        result.candidates.append(
            EngineCandidate(engine=engine, label=label, confidence=confidence, evidence=[evidence])
        )
        if evidence not in result.evidence:
            result.evidence.append(evidence)

    def _rank(self, result: DetectionResult) -> None:
        result.candidates.sort(key=lambda c: -c.confidence)
        if result.engine in EXPORT_ONLY:
            result.warnings.append(
                f"{result.label} fastfiles cannot be read by any public tool. "
                "Extract the map with Greyhound or Wraith and point codport at "
                "that folder instead."
            )

    def _infer_map(self, result: DetectionResult) -> None:
        """Work out the map name and mode from the fastfile names."""
        names = [f.stem for f in result.fastfiles]
        real = [n for n in names if not _NOISE.search(n)]

        if not real and result.input_kind == "asset_dump":
            real = self._map_name_from_dump(Path(result.path), result)

        if not real:
            real = names

        if not real:
            return

        # The shortest name is usually the base map; the rest are variants. A World at War mod folder is named
        # after its map (mods/nazi_zombie_fivenights/nazi_zombie_fivenights.ff), beside helper zones of its own
        # (UGX's ugxm_* rooms): the fastfile that carries the folder's name is the map.
        folder = Path(result.path).name.lower() if Path(result.path).is_dir() else ""
        named = [n for n in real if n.lower() == folder]
        best = named[0] if named else min(real, key=lambda n: (len(n), n))
        result.map_name = best

        lowered = best.lower()
        for prefix, mode in MAP_TYPE_PATTERNS:
            # Prefixes ending in "_" must anchor at the start. Matching them
            # anywhere makes "dump" look like a multiplayer map, because it
            # contains "mp".
            matched = (
                lowered.startswith(prefix)
                if prefix.endswith("_")
                else prefix in lowered
            )
            if matched:
                result.map_type = mode
                result.evidence.append(
                    f'map name "{best}" matches the {mode} naming convention'
                )
                break
        else:
            # Campaign levels carry bare names, so they are known by name: la_2 was "unknown", which hid
            # that it needs the multiplayer profile's campaign handling (spawns, map scripts).
            if result.engine == "t6" and re.sub(r"_\d+$|_1b$", "", lowered) in BO2_CAMPAIGN_LEVELS:
                result.map_type = "campaign"
                result.evidence.append(f'"{best}" is a Black Ops II campaign level')

    def _map_name_from_dump(self, p: Path, result: DetectionResult) -> list[str]:
        """
        Recover the map name from an extracted dump.

        The folder name is the weakest possible evidence -- it is whatever the
        user called the output directory. The dump itself carries the real
        name in two much better places.
        """
        ents = list((p / "maps").glob("*.d3dbsp.ents")) if (p / "maps").is_dir() else []
        if ents:
            name = ents[0].name.removesuffix(".d3dbsp.ents")
            result.evidence.append(f"maps/{ents[0].name} names the map {name!r}")
            return [name]

        zones = list((p / "zone_source").glob("*.zone")) if (p / "zone_source").is_dir() else []
        if zones:
            result.evidence.append(f"zone_source/{zones[0].name} names the zone")
            return [zones[0].stem]

        gsc = list((p / "maps").glob("*.gsc")) if (p / "maps").is_dir() else []
        non_lib = [g.stem for g in gsc if not g.stem.startswith("_")]
        if non_lib:
            best = min(non_lib, key=len)
            result.evidence.append(f"maps/{best}.gsc looks like the map's own script")
            return [best]

        return [p.name]


def detect(path: str | Path) -> DetectionResult:
    """Convenience wrapper."""
    return Detector().detect(path)
